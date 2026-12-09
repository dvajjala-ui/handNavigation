from __future__ import annotations
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.sync_api import Error as PlaywrightError, sync_playwright
from handnavigate.transfer.files import image_metadata, read_url
from handnavigate.live.contracts import LiveError, Scope
from .media import MOTION_LIMITS, media_metadata, original_gif_url, pin_media
from .models import origin

LIMITS={'max_bytes':25*1024*1024,'max_pixels':40_000_000,'min_width':128,'min_height':128}
MOTION_KINDS=('gif','video')
# A run of failed pictures in a row means the source or network is down, not one bad file: stop then.
MAX_FAILURES_IN_A_ROW=8
# One displayed picture -> one candidate: its URLs best first (largest srcset rendition, e.g. Pinterest's
# originals/736x instead of the 236x grid preview), the URL as displayed, its pin id and what the card says it
# is. Pinterest marks GIF pins `pincard-gif-*` and video/story pins `pincard-storyPin-*` (or shows a <video>);
# a video pin's grid image is always a still thumbnail. srcset variants never count as extra pictures.
PIN_CANDIDATES=r'''els => els.slice(0,300).flatMap(e=>{
  const i=e.tagName==='IMG'?e:e.querySelector('img');if(!i)return [];
  if(!i.checkVisibility()||i.closest('[data-test-id="gated-pin-image"],[hidden],[aria-hidden="true"]'))return [];
  const a=i.closest('a[href]');const linked=a&&/\.(png|jpe?g|webp)(\?|$)/i.test(a.href)?[a.href]:[];
  const web=u=>/^https?:/.test(u);
  const shown=[...linked,i.currentSrc,i.src,...(i.srcset||'').split(',').map(s=>s.trim().split(/\s+/)[0])].filter(web)[0]||'';
  const sized=(i.srcset||'').split(',').map(s=>s.trim().split(/\s+/)).filter(p=>p[0]).map(p=>{
    let u='';try{u=new URL(p[0],location.href).href}catch(_){}
    return {u,v:parseFloat(p[1]||'0')||0};}).filter(x=>x.u).sort((x,y)=>y.v-x.v).map(x=>x.u);
  const urls=[...new Set([...linked,...sized,i.currentSrc,i.src].filter(web))].slice(0,4);
  if(!urls.length)return [];
  const pin=(a&&a.href.match(/\/pin\/(\d{1,25})\//)||[])[1]||'';
  const card=i.closest('[data-grid-item],[role="listitem"],[data-test-id="pin"]')||(a&&a.parentElement)||i;
  const marks=Array.from(card.querySelectorAll('[data-test-id]')).map(x=>x.getAttribute('data-test-id')||'');
  const kind=marks.some(m=>m.startsWith('pincard-gif'))?'gif':
    (marks.some(m=>m.startsWith('pincard-storyPin')||m.startsWith('pincard-video'))||card.querySelector('video'))?'video':'still';
  return [{urls,shown,pin,kind}];})'''
# Same-origin read of one pin page from inside the signed-in page (the route guard still checks it).
PIN_PAGE=r'''async u => {const c=new AbortController();const t=setTimeout(()=>c.abort(),15000);
  try{const r=await fetch(u,{credentials:'include',signal:c.signal});const x=await r.text();
      return {status:r.status,text:x.slice(0,4000000)};}
  catch(e){return {status:0,error:String(e).slice(0,200)};}finally{clearTimeout(t);}}'''
DESCRIBE=r'''el => {
 const rect=el.getBoundingClientRect(),style=getComputedStyle(el);
 if(!rect.width||!rect.height||style.visibility==='hidden'||style.display==='none')return null;
 const clean=s=>String(s||'').replace(/\s+/g,' ').trim().slice(0,500);
 const sensitive=/password|secret|token|api.?key|credential|one.?time|cc-number|cc-csc|cvv/i.test([el.type,el.name,el.id,el.autocomplete,el.getAttribute('aria-label')].join(' '))||!!el.closest('[data-private],[data-sensitive]');
 if(sensitive)return null;
 const record=el.closest('article,[data-record],[data-id],[data-item-id],tr,form');
 const data={tag:el.tagName,type:el.type,name:clean(el.getAttribute('aria-label')||Array.from(el.labels||[]).map(l=>l.innerText).join(' ')||el.innerText||el.title||el.placeholder),href:el.href||'',disabled:el.disabled||el.getAttribute('aria-disabled')==='true',attrs:Array.from(el.attributes).filter(a=>a.name!=='style').map(a=>[a.name,a.value]),record:record?clean(record.innerText)+'|'+record.outerHTML.slice(0,3000):''};
 return {...data,fingerprint:JSON.stringify(data)};
}'''


class Browser:
    def __init__(self,folder,policy,cancel,headless=False,channel='chrome',media_origins=()):
        self.folder=Path(folder);self.policy=policy;self.cancel=cancel
        self.headless=headless;self.channel=channel;self.changed=False;self.refs={};self.error=None;self.blocked_requests=[]
        # Origins that serve moving files (Pinterest's v1.pinimg.com). Only the direct, bounded file read may
        # use them; the page itself still cannot load them, so grid videos never stream into the browser.
        self.media_origins=tuple(media_origins);self.skipped=[]
        self.deadline=time.monotonic()+600

    def __enter__(self):
        self.p=sync_playwright().start()
        try:
            self.context=self.p.chromium.launch_persistent_context(str(self.folder/'browser-profile'),
                headless=self.headless,channel=self.channel or None,service_workers='block',accept_downloads=False)
            self.page=self.context.pages[0] if self.context.pages else self.context.new_page()
            self.context.set_default_timeout(12000)
            self.context.route('**/*',self.initial_guard)
            self.context.route_web_socket('**/*',self.deny_socket)
            self.context.on('page',self.popup)
            self.page.on('dialog',lambda dialog:dialog.dismiss())
            # Request-stage CDP interception validates EVERY redirect hop.
            self.cdp=self.context.new_cdp_session(self.page)
            self.main_frame_id=self.cdp.send('Page.getFrameTree')['frameTree']['frame']['id']
            self.cdp.on('Fetch.requestPaused',self.guard)
            self.cdp.send('Fetch.enable',{'patterns':[{'urlPattern':'*','requestStage':'Request'}]})
            self.page.on('download',lambda download:download.cancel())
            return self
        except BaseException:
            if hasattr(self,'context'):
                self.context.close()
            self.p.stop();raise

    def __exit__(self,*_):
        try:self.context.close()
        finally:self.p.stop()

    def popup(self,page):
        self.error='A popup requires manual sign-in or review.'
        page.close()

    def initial_guard(self,route):
        try:
            self.policy.url(route.request.url,images=True)
            if route.request.is_navigation_request() and route.request.frame!=self.page.main_frame:
                raise PermissionError('Only the main task frame may navigate.')
            route.continue_()
        except Exception:
            route.abort('blockedbyclient')

    def deny_socket(self,ws):
        # An intercepted route never reaches a server unless connect_to_server()
        # is explicitly called. Sink messages locally and stop the task. Calling
        # close() inside this sync route callback can deadlock older drivers.
        self.error='WebSockets are disabled for this task; no server connection was made.'
        ws.on_message(lambda _message:None)

    def guard(self,event):
        try:
            u=urlsplit(event['request']['url'])
            if u.scheme in ('http','https'):
                self.policy.url(event['request']['url'],images=True)
            elif u.scheme not in ('data','blob','about','chrome-error'):
                raise PermissionError('Unsupported request scheme.')
            self.cdp.send('Fetch.continueRequest',{'requestId':event['requestId']})
        except Exception:
            is_main=event.get('frameId')==self.main_frame_id
            if len(self.blocked_requests)<100:
                self.blocked_requests.append({'url':event['request']['url'].split('?')[0],
                    'resource_type':event.get('resourceType'),'main_frame':is_main})
            if event.get('resourceType')=='Document' and is_main:
                self.error='Navigation left saved website permissions: '+event['request']['url'].split('?')[0]
            try:self.cdp.send('Fetch.failRequest',{'requestId':event['requestId'],'errorReason':'BlockedByClient'})
            except Exception:pass

    def check(self):
        if self.cancel.is_set():raise InterruptedError('Task stopped.')
        if time.monotonic()>self.deadline:raise TimeoutError('Browser task reached its 10-minute limit.')
        if self.error:raise RuntimeError(self.error)

    def navigate(self,url):
        self.check();self.policy.url(url)
        self.page.goto(url,wait_until='domcontentloaded',timeout=30000)
        self.page.wait_for_timeout(400);self.check();self.policy.url(self.page.url)

    def account(self,marker):
        if not marker or marker not in self.page.locator('body').inner_text(timeout=10000):
            raise RuntimeError('Expected account or owned-page marker is absent. Sign in or review the task.')

    def observe(self):
        self.check();self.refs={};controls=[]
        for element in self.page.query_selector_all('button,a[href],input,textarea,select,[role=button]')[:250]:
            info=element.evaluate(DESCRIBE)
            if not info:continue
            ref='e'+str(len(controls)+1)
            self.refs[ref]=(element,info)
            controls.append({'ref':ref,**{k:info[k] for k in ('tag','type','name','href','disabled') if k in info}})
        text=self.page.locator('body').inner_text()[:10000]
        return {'url':self.page.url,'title':self.page.title(),'text':text,'controls':controls}

    def perform(self,action,marker):
        self.check()
        if action.action=='navigate':self.navigate(action.url);return
        if action.action=='scroll':self.page.mouse.wheel(0,700);self.page.wait_for_timeout(300);return
        if action.action=='wait':self.page.wait_for_timeout(1000);return
        if action.action in ('observe','finish'):return
        self.account(marker)
        if action.ref not in self.refs:raise ValueError('Model selected an unknown or stale control reference.')
        element,before=self.refs[action.ref]
        current=element.evaluate(DESCRIBE)
        if not current or current['fingerprint']!=before['fingerprint']:
            raise RuntimeError('Control or enclosing business record changed before action.')
        if current['disabled']:raise RuntimeError('Control is disabled.')
        if action.action=='fill' and current.get('type') not in ('text','search','email','url','number','tel','') and current['tag']!='TEXTAREA':
            raise RuntimeError('This field requires manual interaction.')
        # Record uncertainty before any browser action that may have an effect.
        self.changed=True
        if action.action=='click':element.click(timeout=10000)
        elif action.action=='fill':element.fill(action.value,timeout=10000)
        self.refs={};self.page.wait_for_timeout(300);self.check()

    def pin_candidates(self,selector):
        return self.page.locator(selector).evaluate_all(PIN_CANDIDATES)

    def candidates(self,selector,ranked=False):
        """One entry per displayed picture. Plain: the URL as displayed. ranked=True: that picture's URLs best first
        (largest srcset rendition, e.g. Pinterest's originals/736x instead of the 236x grid preview), still one
        entry per picture so srcset variants never count as extra images."""
        found=self.pin_candidates(selector)
        return [c['urls'] for c in found] if ranked else [c['shown'] for c in found if c['shown']]

    def scope(self):
        p=self.policy.permissions
        return Scope(tuple(sorted(set(p.browser_origins+p.image_origins+list(self.media_origins)))),max_actions=60)

    def read_image(self,url):
        self.check();self.policy.url(url,images=True)
        data=read_url(self.context,self.scope(),url,LIMITS['max_bytes'],time.monotonic()+30)
        return data,image_metadata(data,LIMITS)

    def read_picture(self,url):
        """One collected picture. Stills as read_image; a GIF (a GIF pin's largest rendition is its GIF) must
        also fit the motion limits, so the sticker worker never receives one it would refuse."""
        self.check();self.policy.url(url,images=True)
        data=read_url(self.context,self.scope(),url,LIMITS['max_bytes'],time.monotonic()+30)
        return data,media_metadata(data,LIMITS)

    def read_media(self,url):
        """A GIF or MP4 within the motion byte limit, from an image origin or a declared media origin."""
        self.check()
        if origin(url) not in self.media_origins:self.policy.url(url,images=True)
        data=read_url(self.context,self.scope(),url,MOTION_LIMITS['max_bytes'],time.monotonic()+30)
        return data,media_metadata(data,LIMITS)

    def skip(self,url,error):
        if len(self.skipped)<60:self.skipped.append({'url':url.split('?')[0],'reason':str(error)[:160]})

    def read_still(self,urls):
        """Largest rendition first; fall back to the next one if it can't be read. The last failure is raised."""
        for option in urls:
            try:
                data,meta=self.read_picture(option)
            except (LiveError,PermissionError) as error:
                if option is urls[-1]:raise
                self.skip(option,error);continue
            return data,meta,option,'gif' if meta['animated'] and meta['mime']=='image/gif' else 'still'

    def pin_page(self,pin):
        self.check()
        url=origin(self.page.url)+'/pin/'+pin+'/'
        self.policy.url(url)
        try:result=self.page.evaluate(PIN_PAGE,url)
        except PlaywrightError as error:raise LiveError('Pin page read failed: '+str(error)[:120]) from None
        self.check()
        if result.get('status')!=200:
            raise LiveError('Pin page HTTP '+str(result.get('status'))+' '+str(result.get('error') or ''))
        return result['text']

    def motion_urls(self,candidate):
        """Best first: a GIF pin's original next to its thumbnail, then what the pin's own page lists."""
        tried=set()
        if candidate['kind']=='gif':
            url=next(filter(None,map(original_gif_url,candidate['urls'])),None)
            if url:tried.add(url);yield url,'gif',None
        gif_origins=self.policy.permissions.image_origins
        for found in pin_media(self.pin_page(candidate['pin']),candidate['pin'],self.media_origins,gif_origins):
            if found['url'] in tried:continue
            tried.add(found['url'])
            yield found['url'],found['kind'],found.get('duration_ms')

    def read_motion(self,candidate):
        """The moving file of a GIF/video pin, or None so the caller keeps the pin's still."""
        try:
            for url,kind,duration in self.motion_urls(candidate):
                if duration and duration>MOTION_LIMITS['max_seconds']*1000:
                    self.skip(url,'Listed duration is over the motion limit');continue
                try:
                    data,meta=self.read_media(url)
                except (LiveError,PermissionError) as error:
                    self.skip(url,error);continue
                if meta['animated']:return data,meta,url,kind
                self.skip(url,'Not animated')
        except (LiveError,PermissionError) as error:
            self.skip(candidate['urls'][0],error)
        return None

    def collect(self,plan,folder,known,record,motion=False):
        """Download up to max_items pictures, each at its largest readable rendition (a GIF pin's is its GIF).
        With motion, a video pin also brings the MP4 its own page lists, and a GIF pin its original GIF even when
        the grid does not offer it; a pin without a readable moving file keeps its still.
        One bad picture is skipped and noted, not fatal; eight in a row end the run."""
        self.navigate(plan.start_url)
        items=[];seen=set();seen_hashes=set(known);failures=0
        folder.mkdir(parents=True,exist_ok=True)
        for _ in range(10):
            self.check()
            for candidate in self.pin_candidates(plan.image_selector):
                urls=candidate['urls']
                if any(u in seen for u in urls):continue
                seen.update(urls)
                if len(seen)>500:break
                got=None
                if motion and candidate['kind'] in MOTION_KINDS and candidate['pin']:
                    got=self.read_motion(candidate)
                if got is None:
                    try:
                        # check() inside each read keeps Stop and the time limit effective between attempts.
                        got=self.read_still(urls)
                    except (LiveError,PermissionError) as error:
                        self.skip(urls[-1],error);failures+=1
                        if failures>=MAX_FAILURES_IN_A_ROW:raise
                        continue
                failures=0
                data,meta,source,kind=got
                if meta['sha256'] in seen_hashes:continue
                seen_hashes.add(meta['sha256'])
                file=folder/(meta['sha256']+meta['extension'])
                with file.open('xb') as output:output.write(data)
                item={**meta,'file':str(file),'source':source,'kind':kind}
                if kind!='still' and candidate['shown'] and candidate['shown']!=source:item['preview']=candidate['shown']
                if candidate.get('pin'):item['pin_id']=candidate['pin']
                if '/originals/' in source:item['rendition']='original'
                items.append(item);record(item)
                if len(items)>=plan.max_items:return items
            if len(seen)>500:break
            self.page.mouse.wheel(0,800);self.page.wait_for_timeout(500)
        return items

    def gallery(self,plan,hashes):
        self.navigate(plan.gallery_url);self.account(plan.account_marker)
        found=set()
        for url in self.candidates(plan.image_selector)[:300]:
            self.check()
            _,meta=self.read_image(url)
            if meta['sha256'] in hashes:found.add(meta['sha256'])
        return found

    def upload(self,plan,items,effect):
        expected={i['sha256'] for i in items}
        present=self.gallery(plan,expected)
        for item in items:
            self.check();key='upload:'+item['sha256']
            prior=effect(key)
            if item['sha256'] in present:
                effect(key,'VERIFIED',item);continue
            if prior and prior['state']=='STARTED':
                raise RuntimeError('Previous upload is uncertain and absent from the checked gallery. Review before retry.')
            self.navigate(plan.upload_url);self.account(plan.account_marker)
            file=Path(item['file']);data=file.read_bytes()
            if hashlib.sha256(data).hexdigest()!=item['sha256']:raise RuntimeError('Downloaded file changed before upload.')
            control=self.page.locator(plan.file_selector)
            if control.count()!=1:raise RuntimeError('Expected one exact upload input.')
            effect(key,'STARTED',item);self.changed=True
            control.set_input_files(str(file))
            if plan.submit_name:self.page.get_by_role('button',name=plan.submit_name,exact=True).click()
            # Wait for the original request; never repeat the submission.
            try:self.page.wait_for_load_state('networkidle',timeout=45000)
            except Exception:raise RuntimeError('Upload did not settle; review before retry.')
            found=set()
            for _ in range(4):
                found=self.gallery(plan,expected)
                if item['sha256'] in found:break
                self.page.wait_for_timeout(1000)
            if item['sha256'] not in found:raise RuntimeError('Persisted original could not be verified. Upload was not resubmitted.')
            present|=found;effect(key,'VERIFIED',item)
        return len(present & expected)

    def instagram(self,plan,effect):
        u=urlsplit(plan.start_url)
        username=u.path.strip('/')
        if origin(plan.start_url)!='https://www.instagram.com' or not re.fullmatch(r'[A-Za-z0-9._]{1,30}',username) or plan.account_marker!=username:
            raise ValueError('Use your exact Instagram profile URL and matching username.')
        self.navigate(plan.start_url)
        self.account(username)
        def signed_in_profile():
            profile=self.page.locator(f'a[href="/{username}/"]').filter(has=self.page.get_by_text('Profile',exact=True))
            if profile.count()!=1:
                raise RuntimeError('The signed-in navigation Profile link does not identify the configured account. Review login or site markup.')
        signed_in_profile()
        links=[]
        for _ in range(5):
            links=list(dict.fromkeys(links+self.page.locator('a[href^="/p/"],a[href^="/reel/"]').evaluate_all('els=>els.map(e=>e.href)')))
            if len(links)>=plan.max_items:break
            self.page.mouse.wheel(0,900);self.page.wait_for_timeout(700)
        verified=0
        for url in links[:plan.max_items]:
            self.check()
            if origin(url)!='https://www.instagram.com':raise RuntimeError('Post origin changed.')
            self.navigate(url)
            signed_in_profile()
            articles=self.page.locator('article')
            if articles.count()!=1:raise RuntimeError('Expected one unambiguous post article.')
            article=articles.first
            if not article.locator(f'a[href="/{username}/"]').count():raise RuntimeError('Post author does not match the configured own profile.')
            unlike=article.locator('button').filter(has=self.page.locator('svg[aria-label="Unlike"]'))
            if unlike.count()==1:
                effect('like:'+url,'VERIFIED',{'post':url});verified+=1;continue
            prior=effect('like:'+url)
            if prior and prior['state']=='STARTED':raise RuntimeError('An earlier like is uncertain. Review the post instead of toggling again.')
            like=article.locator('button').filter(has=self.page.locator('svg[aria-label="Like"]'))
            if like.count()!=1:raise RuntimeError('Expected one English Like control. Login, localization or markup needs attention.')
            effect('like:'+url,'STARTED',{'post':url});self.changed=True;like.click()
            unlike.wait_for(state='visible',timeout=10000)
            effect('like:'+url,'VERIFIED',{'post':url});verified+=1
        if not links:raise RuntimeError('No own-profile posts found. Check login, profile and site markup.')
        return {'verified_likes':verified,'scanned_posts':min(len(links),plan.max_items),'verification':'Current post author and visible Unlike state'}

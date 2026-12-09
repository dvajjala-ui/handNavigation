-- 18+ GIF topics for StickerDock v2 (owner, 9 December 2026: 18+ humour in video stickers as well as image stickers).
-- Their keys contain "gif", so the collector brings each pin's GIF or MP4 (core/sources.py wants_motion), and
-- StickerDock's worker keeps their stickers in its 18+ lane (create.adult_topic reads the GIF form of an 18+ topic).
-- Adult humour on non-explicit clips only: the worker rejects sexually explicit images and anything involving minors.
-- Like every topic these start unverified until a real signed-in run on exactly this URL is imported
-- (stickerlyv2/tools/earn-sticker-topics.sh). Additive and idempotent.
begin;

insert into public.collection_topics (key,label,pinterest_url,reddit_subreddit,reddit_url) values
 ('adult_humor_gifs','Adult humour GIFs (18+)','https://in.pinterest.com/search/pins/?q=adult%20humor%20gif','dirtymemes',
  'https://www.reddit.com/r/dirtymemes/top/?t=month'),
 ('dark_humor_gifs','Dark humour GIFs (18+)','https://in.pinterest.com/search/pins/?q=dark%20humor%20gif','DarkHumorAndMemes',
  'https://www.reddit.com/r/DarkHumorAndMemes/top/?t=month'),
 ('double_meaning_gifs','Double meaning GIFs (18+)','https://in.pinterest.com/search/pins/?q=double%20meaning%20funny%20gif','DirtyJokes',
  'https://www.reddit.com/r/DirtyJokes/top/?t=month')
on conflict (key) do nothing;

commit;

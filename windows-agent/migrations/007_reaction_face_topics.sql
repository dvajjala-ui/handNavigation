-- Reaction-face and ready-cut sticker topics for StickerDock v2 (owner, 10 December 2026: "they are memes, not
-- stickers ... collect better pictures"). Apply after 006. Idempotent (CollectionDB.migrate() re-runs it).
-- Every topic so far searches for memes, and a meme is a page to read: of StickerDock's 177 live stickers, about one
-- in four worked as a sticker. A sticker is one face or character with one feeling, so these topics search for
-- exactly that: reaction faces, expressions, and pictures already cut out as stickers.
-- Like every topic these start unverified: a source becomes collectable only after a real signed-in run on exactly
-- this URL is imported (tools/earn-sticker-topics.sh).
begin;

insert into public.collection_topics (key,label,pinterest_url,reddit_subreddit,reddit_url) values
 ('reaction_faces','Reaction faces','https://in.pinterest.com/search/pins/?q=funny%20reaction%20face',
  'reactionpics','https://www.reddit.com/r/reactionpics/top/?t=month'),
 ('funny_expressions','Funny face expressions','https://in.pinterest.com/search/pins/?q=funny%20face%20expression%20reaction',
  'reactionpics','https://www.reddit.com/r/reactionpics/top/?t=month'),
 ('bollywood_reactions','Bollywood reaction faces','https://in.pinterest.com/search/pins/?q=bollywood%20reaction%20face%20meme',
  'BollywoodMemes','https://www.reddit.com/r/BollywoodMemes/top/?t=month'),
 ('indian_meme_faces','Indian meme faces','https://in.pinterest.com/search/pins/?q=indian%20meme%20face%20reaction',
  'IndianDankMemes','https://www.reddit.com/r/IndianDankMemes/top/?t=month'),
 ('cartoon_reactions','Cartoon reaction faces','https://in.pinterest.com/search/pins/?q=cartoon%20character%20reaction%20face%20funny',
  'reactionpics','https://www.reddit.com/r/reactionpics/top/?t=month'),
 ('sticker_png','Ready-cut sticker pictures','https://in.pinterest.com/search/pins/?q=funny%20sticker%20png',
  'stickers','https://www.reddit.com/r/stickers/top/?t=month'),
 ('whatsapp_stickers','WhatsApp stickers','https://in.pinterest.com/search/pins/?q=whatsapp%20stickers%20funny',
  'stickers','https://www.reddit.com/r/stickers/top/?t=month')
on conflict (key) do nothing;

commit;

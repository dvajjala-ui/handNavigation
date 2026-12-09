-- Moving pictures: a Pinterest GIF pin arrives as its original GIF and a video pin as an MP4 (2026-12-09).
-- Additive: the check only widens, so every existing row still passes. Apply after 004_meme_and_gif_topics.sql.
-- CollectionDB.ensure_bucket() adds the same two types to the private bucket's allowed list.
begin;

alter table public.collected_images drop constraint if exists collected_images_mime_type_check;
alter table public.collected_images add constraint collected_images_mime_type_check
  check (mime_type in ('image/jpeg','image/png','image/webp','image/gif','video/mp4'));

commit;

# channel_info fixtures

Trimmed real yt-dlp output (`--flat-playlist --dump-single-json --playlist-items 0`)
for UCbta0n8i6Rljh0obO7HzG9A.

- `channel_tab.json`: recorded 2026-12-11 (thumbnails). Extended 2026-12-15 with
  `channel`, `channel_id` and `title`, copied from a live `/channel/<id>` run with
  yt-dlp 2026.10.21 (#456). Note `title` is "Joseph Carlson - Videos": the name
  is read from `channel`, never `title`.
  Extended again 2026-12-15 with `uploader_id` and `uploader_url`, copied from one
  live public read of `https://www.youtube.com/channel/UCbta0n8i6Rljh0obO7HzG9A`
  with yt-dlp 2026.10.21 (#468). `uploader_id` is `@JosephCarlsonShow`: the only
  key the code reads for the handle. The live `channel_url` is the
  `/channel/UC...` URL and carries **no handle**, so it is not read (and not in the
  fixture); `uploader_url` is recorded but not read either. Nothing but those
  public fields was added.
- `uploads.json`: recorded 2026-12-11.

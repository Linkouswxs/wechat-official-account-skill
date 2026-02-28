---
name: wechat-official-account-skill
description: >
  Publish WeChat Official Account drafts with only appid/secret.
  Use when users ask to create/upload WeChat article drafts, upload cover images,
  replace content image placeholders, or test WeChat Official Account API permissions.
  Triggers: "微信公众号", "微信草稿", "图文发布", "wechat draft", "wechat upload".
---

# WeChat Official Draft Publisher

Use this skill when the goal is to publish a WeChat Official Account draft directly with
official API credentials (`WECHAT_APP_ID`, `WECHAT_APP_SECRET`) and no Coze runtime.

## Inputs

- `WECHAT_APP_ID`
- `WECHAT_APP_SECRET`
- Title and HTML content
- Optional cover image (`thumb_image`)
- Optional placeholder images in HTML: `{{img:path_or_url}}`

## Workflow

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. Configure credentials:
```bash
cp .env.example .env
```

3. Create a draft:
```bash
python scripts/publish_wechat_draft.py \
  --title "测试草稿" \
  --content-file ./article.html \
  --thumb-image ./cover.jpg
```

4. Use placeholders if needed:
```html
<p>正文段落</p>
<img src="{{img:./section-1.jpg}}" />
```
The script uploads each placeholder image through `media/uploadimg` and replaces it with the
returned URL before calling `draft/add`.

## Notes

- Keep secrets only in `.env`; never hardcode credentials.
- `thumb_media_id` is recommended for article drafts. If omitted, WeChat may reject the request.
- If API returns `errcode`, treat it as permission or parameter mismatch and inspect returned JSON.


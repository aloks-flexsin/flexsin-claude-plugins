# 0021: The product is "Central: Auto-Runner", with a plain enterprise look

Status: **accepted** (2027-01-01, a person chose the name, the colours and the scope). Amends 0016, sections 1 and 5: the
name Cairnwright, its logo and its night-trail website are replaced. Workspaces, accounts and invite requests stay.

## Decisions

1. **The name is `Central: Auto-Runner`**, "Central" for short later in a text. `BRAND_NAME` in `ui.py` is the one place
   pages take it from.
2. **Only what people see changes**, as in 0016: the plugin id, the `/auto-runner:*` commands, the `flexsin-central` MCP
   key and `serverInfo.name`, `central://`, the variables, the cookies, the setup marker and the deploy host stay.
3. **The name has a colon.** A YAML header value with it must be in quotes, and so must a mail sender name
   (`"Central: Auto-Runner" <...>`); tests cover both.
4. **Flexsin's colours**: navy, blue and a little orange on white, on the website and in the app (light and dark). They come
   from the design system in the ERP repository, whose values are **proposed, not official** brand values. Orange is for
   shapes and never for text on white (2.8:1). The app's status colours keep their meaning.
5. **The logo** is our own mark, not Flexsin's: white lanes that meet in one orange tile, on navy.
6. **The scene shows the process as a production line**: a queue, three separate bays, one test gate, one task that waits
   for an answer, and a finished stack. The rules of 0016 stay: one same-origin script, decoration only, a drawn fallback,
   still frames for reduced motion, no invented customers, quotes or figures.

## Needs a person

- A trademark check of the name, and the official Flexsin colour values if they differ.
- Apps that are already connected (Claude, Gemini, ChatGPT) may show the old name and icon until they are reconnected.

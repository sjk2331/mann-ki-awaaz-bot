# Mann ki Awaaz - Instagram automation

Every evening at ~7 PM the bot writes **tomorrow's two Reels** (morning + night), records the Hindi voice,
builds the video and sends both to you on **Telegram**. You tap **Approve**, **Drop**, or *reply with notes*
and it redoes the video. At 7:30 AM / 10:30 PM (IST) approved videos are posted to Instagram.
**Nothing is ever posted unless you approved it.** Until you flip one switch, posting stays in *dry-run* (no real posts).

```
19:00  Claude writes script -> checks it -> Hindi voice -> video -> Telegram preview
you    Approve / Drop / reply with changes
07:30  morning Reel posts      22:30  night Reel posts   (only if approved)
```

What is checked automatically: the Gita shlok text always comes from `data/gita_verses.json` (Claude never writes it);
a second Claude pass reviews spelling, originality, tone and safety; scripts that fail are rewritten (up to 3 tries).

> **Status: not yet run live.** The video rendering, Hindi caption shaping and the approve/redo/expiry/post logic were tested
> with fakes. Edge TTS, Telegram, R2 and Instagram could not be reached from where this was built, so
> **steps 7-9 below exist to test those one at a time before anything real is posted.**

---

## 1. Put the project on GitHub
1. Create a new repository on github.com named `mann-ki-awaaz-bot`. Choose **Public** (free unlimited run-time; your secrets stay private). *Private also works, see the note in `.github/workflows/tick.yml`.*
2. Upload everything from this folder (use "Add file -> Upload files" and drag the files and folders in, or use GitHub Desktop).
3. **Create the workflow file by hand** (it is the one file that cannot be copied to your PC automatically): in the repo click "Add file -> Create new file", type the name `.github/workflows/tick.yml` (typing the slashes creates the folders), open `workflow-tick.yml` from this folder, copy all of it, paste it in, and click "Commit changes".

## 2. Telegram bot (5 min)
1. In Telegram open **@BotFather** -> `/newbot` -> pick a name -> copy the **token** (looks like `123456:ABC...`).
2. Open your new bot and press **Start**, send "hi".
3. Get your chat id: open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser and find `"chat":{"id":123456789`. That number is `TELEGRAM_CHAT_ID`. (Or message **@userinfobot**.)

## 3. Cloudflare R2 video storage (10 min)
1. Cloudflare dashboard -> **R2** -> **Create bucket** (e.g. `mka-videos`).
2. Bucket -> **Settings** -> **Public access** -> enable the **r2.dev subdomain**. Copy the public URL (`https://pub-xxxx.r2.dev`). This is `R2_PUBLIC_URL`.
3. R2 -> **Manage API tokens** -> **Create API token** -> permission **Object Read & Write** for that bucket. Copy **Access Key ID** and **Secret Access Key**.
4. Your **Account ID** is on the R2 overview page.

## 4. Other keys
- **Anthropic API key**: console.anthropic.com -> API keys. (This is billed separately from a Claude subscription. Check the usage page after your first test day to see the real cost.)
- **Pexels API key** (free, optional but gives real footage): pexels.com/api. Without it the bot uses a generated dark animated background.

## 5. Instagram values (you already did this)
`IG_ACCESS_TOKEN` (token with publish permission) and `IG_USER_ID` (your Instagram account ID) from the Meta app page.

## 6. Add them to GitHub
Repo -> **Settings -> Secrets and variables -> Actions**.
**Secrets** (tab "Secrets" -> New repository secret):

| Name | Value |
|---|---|
| `ANTHROPIC_API_KEY` | your Anthropic key |
| `TELEGRAM_BOT_TOKEN` | from BotFather |
| `TELEGRAM_CHAT_ID` | your chat id |
| `PEXELS_API_KEY` | optional |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `R2_PUBLIC_URL` | from step 3 |
| `IG_USER_ID`, `IG_ACCESS_TOKEN` | from step 5 |

**Variables** (tab "Variables"): `DRY_RUN` = `true`, and `IG_TOKEN_ISSUED` = today's date like `2026-12-20`.

## 7. Test 1 - video + Telegram only (no Claude cost)
Actions tab -> **tick** -> **Run workflow** -> generate_now = `night`, date = `today`, offline = **on**.
After a few minutes a video should arrive in Telegram with buttons. **Listen to it:** is the Hindi voice natural? Are captions correct?
Tap **Approve**. Within ~15 minutes the bot replies; in dry-run it says it *would* have posted.

## 8. Test 2 - with Claude writing
Run it again with offline **off**. Read the script in the Telegram caption, try replying to the video with a note
(e.g. "hook thoda naram karo") and check the new version.

## 9. Go live
1. Do one **real** post: set Variable `DRY_RUN` = `false`, approve a video, and watch it appear on Instagram.
2. If anything fails you get a Telegram message with the reason (see Troubleshooting).
3. After that the daily rhythm runs by itself. `/status` in Telegram shows what is scheduled.

---

## Everyday use
- ~7 PM: two videos arrive. Approve / Drop / reply with notes. Unapproved videos are **skipped** at their slot time.
- Approving late (up to 3 hours after the slot) still posts at the next check.
- Change the weekly plan in `config.yaml` (`week:`) and turn on more series in `data/series.yaml` (`enabled: true`).
- Add more Gita verses in `data/gita_verses.json` (always copy the text from a trusted edition such as Gita Press).
- Add your own royalty-free music files to `assets/music/` (otherwise a soft generated drone is used). Check each track's licence.

## Things to do on a calendar
- **Every ~50 days: renew the Instagram token** (it expires at ~60 days). The bot reminds you on Telegram from day 45. Update `IG_ACCESS_TOKEN` and `IG_TOKEN_ISSUED`.
- **Verify the 13 shloks once** against a trusted edition before the first live post. They were written from memory.

## Troubleshooting
| Symptom | Likely cause |
|---|---|
| No Telegram message at all | wrong `TELEGRAM_CHAT_ID`, or you never pressed Start on the bot |
| "Edge TTS failed, using backup voice" in the caption | Microsoft blocked the runner for a moment. Tap "new version" later. Drop it if the voice sounds robotic |
| Instagram error "Media upload has failed" | `R2_PUBLIC_URL` isn't truly public, or the file is gone. Open the URL in a browser |
| Instagram error about permissions / token | token expired or missing the content-publish permission. Generate a new one |
| Nothing runs on schedule | Actions tab -> enable workflows. GitHub pauses schedules on repos with 60 days of no activity |
| A post shows "may or may not have gone out" | Check Instagram by hand. The bot never retries unclear cases, to avoid double posting |

## Files
`src/mka/` code - `config.yaml` times & weekly plan - `data/series.yaml` series prompts - `data/gita_verses.json` verified verse text -
`state/state.json` what has been made/posted (auto-updated) - `tests/test_flow.py` logic test (`python3 tests/test_flow.py`).

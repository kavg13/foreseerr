<p align="center">
  <img src="app/static/banner.webp" alt="Foreseerr" width="820">
</p>

<h3 align="center">Spot it before it's out.</h3>

<p align="center">
  Request anime, TV shows and movies the day they're <i>announced</i>.<br>
  Foreseerr hands them to Sonarr, Radarr and Seerr the moment those can take them.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/dependencies-none-8b5cf6" alt="No dependencies">
  <img src="https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/license-MIT-3b82f6" alt="MIT license">
  <a href="https://ko-fi.com/openmindgaming"><img src="https://img.shields.io/badge/support-Ko--fi-FF5E5B?logo=kofi&logoColor=white" alt="Support on Ko-fi"></a>
</p>
<p align="center">
  <img src="https://img.shields.io/badge/Sonarr-35c5f4?logo=sonarr&logoColor=white" alt="Sonarr">
  <img src="https://img.shields.io/badge/Radarr-ffc230?logo=radarr&logoColor=black" alt="Radarr">
  <img src="https://img.shields.io/badge/Seerr-6366f1" alt="Seerr">
  <img src="https://img.shields.io/badge/Plex-ebaf00?logo=plex&logoColor=black" alt="Plex">
  <img src="https://img.shields.io/badge/Discord-5865F2?logo=discord&logoColor=white" alt="Discord">
  <img src="https://img.shields.io/badge/Tautulli-e5a00d" alt="Tautulli">
</p>

---

Foreseerr watches for shows and movies that have been announced but aren't listed anywhere
your *arr stack can use yet. You (and your Plex friends) can say "I want that" early, and it
takes care of the rest. It works **alongside** Seerr, Sonarr and Radarr, not instead of them.

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>🔭 Spotted</h3>
      New announcements from <b>AniList</b>, <b>MyAnimeList</b> and <b>TMDB</b>, often months
      before Sonarr or Seerr can see them.
    </td>
    <td width="33%" valign="top">
      <h3>✋ Requested</h3>
      Approve with a ✅ in a <b>Discord DM</b> or on the web page. Friends sign in with
      <b>Plex</b> and hit Request.
    </td>
    <td width="33%" valign="top">
      <h3>📥 Delivered</h3>
      Shows go to <b>Sonarr</b> the day TheTVDB lists them, movies to <b>Radarr</b>, and
      friends' requests to <b>Seerr</b> under their own account.
    </td>
  </tr>
</table>

Nobody has to remember to search for a show again months later.

## 📸 Screenshots

<p align="center">
  <img src="docs/screenshot-desktop.webp" alt="Foreseerr on desktop" width="100%">
</p>
<p align="center">
  <img src="docs/screenshot-signin.webp" alt="Sign-in page" width="58%">
  &nbsp;
  <img src="docs/screenshot-mobile.webp" alt="Foreseerr on a phone" width="27%">
</p>

## 💡 Why it exists

Sonarr only gets show data from TheTVDB (through its own metadata server), and Seerr uses
TMDB. A show announced today often isn't on either for months, so you can't request it.
Neither app can be pointed at another database, and made-up IDs would clash with the real
entries later. So Foreseerr keeps its own watchlist and waits for the real listing.

## 🧰 Requirements

| | |
|---|---|
| **Sonarr** v4 (API v3) | required |
| **Seerr** (Overseerr or Jellyseerr API) | required: sign-in is limited to Seerr users, and friends' requests are filed there |
| **Plex** | required: people sign in with their Plex account |
| **Radarr** | optional: movies |
| **Tautulli** | optional: the "For you" tab |
| **A Discord bot** | optional: approval DMs and requester messages ([see below](#-discord)) |
| **SMTP** | optional: email for requesters who haven't linked Discord |

It's pure Python (standard library only) and stores everything in one SQLite file.

## 🚀 Quick start (Docker Compose)

```sh
git clone <this repo> foreseerr && cd foreseerr
cp .env.example .env && chmod 600 .env     # fill it in
mkdir -p data && sudo chown 568:568 data   # the container runs as uid/gid 568
docker compose up -d --build
```

Open `http://<host>:8790` and sign in with the Plex account of a **Seerr admin**. Seerr
admins get the admin view in Foreseerr.

On startup Foreseerr creates its import lists in Sonarr (and Radarr, if configured). They
are named `Foreseerr: anime`, `Foreseerr: TV`, `Foreseerr: movies` and optionally
`Foreseerr: kids movies`. Check their root folders and quality profiles afterwards.

> **Important:** keep Sonarr's and Radarr's **Settings → Import Lists → Clean Library Level**
> on **Disabled**. Shows leave Foreseerr's lists once they've been added. With cleaning
> turned on, Sonarr/Radarr would delete them again. Foreseerr logs a warning if it's on.

## 🔒 Security

Foreseerr is meant to be reachable from the internet so friends can use it. Before you
expose it:

- **Put it behind a reverse proxy with HTTPS** (Nginx Proxy Manager, Caddy, Traefik…). The
  built-in server has no TLS, rate limiting or connection timeouts. The proxy must pass
  `Host` (or `X-Forwarded-Host`) and `X-Forwarded-Proto`.
- **Set `LIST_KEY`** to a long random string (`openssl rand -hex 24`). Sonarr/Radarr send it
  to read the lists. Without it, the lists are switched off.
- **Set `ALLOWED_HOSTS`** to exactly the host names people use. Sign-in only returns to
  these, and POSTs from any other origin are refused.
- Keep `.env` private (`chmod 600`). It holds your API keys and bot token.

How access works:

- Only Plex accounts that are Seerr users can sign in. Admins are Seerr users with the
  Admin permission. Access is re-checked against Seerr on every request, so removing someone
  from Seerr locks them out right away.
- Sessions are random tokens, stored hashed, in `HttpOnly`, `SameSite=Lax` cookies (`Secure`
  over HTTPS). They last `SESSION_DAYS` (30) days.
- POSTs must be JSON from an allowed origin, which blocks cross-site requests.
- Only `/`, `/health`, `/static/*`, `/manifest.json` and the sign-in routes work without a
  session. `/health` shows item counts only.

## 💬 Discord

> **About the original setup.** Foreseerr was built for a server that already runs a
> **custom Discord bot** (called "Plex Bot", not part of this repo). That bot already
> receives Seerr's webhooks and DMs each user about their requests (approved, available,
> and so on). Foreseerr *borrows that bot's token* and talks to Discord's REST API only,
> with no gateway connection, so the existing bot keeps running undisturbed.
> **Most setups don't have a bot like that, and you don't need one.**

What Foreseerr uses Discord for:

1. **Approval DMs to the admin** (`ADMIN_DISCORD_ID`). Each new announcement is one DM with
   ✅ / ❌ reactions. Only the admin's reactions count.
2. **Messages to requesters** ("held until it's listed", "sent to Seerr", "cancelled"),
   sent to the Discord user ID they've set in **Seerr → their profile → Settings →
   Notifications → Discord User ID**.

To set it up without an existing bot:

1. Create an application and bot at <https://discord.com/developers/applications>. It needs
   no privileged intents. Copy its token into `DISCORD_TOKEN`.
2. Invite the bot to a server that you and your users are in. Discord only lets a bot DM
   people who share a server with it, and who allow DMs from that server's members.
3. Set `ADMIN_DISCORD_ID` to your own user ID. Turn on Developer Mode, then right-click
   your name → Copy User ID.
4. Optional: set `BOT_NAME` to the bot's name. It's used in messages and on the page ("You'll
   get the usual *BOT_NAME* message when it's ready"). Leave it empty for generic wording.

**After a request is filed in Seerr**, Seerr's own notification agents take over:
approved and available messages come from whatever you've set up in Seerr. Seerr's built-in
Discord agent posts to a channel through a webhook. It doesn't send DMs, which is why the
original setup has its own bot.

**Without Discord** everything still works. New announcements wait in the web page's "To
decide" tab, and requesters get email (if SMTP is set) or no message.

## 👥 Sign-in and roles

- **Sign in with Plex** uses the same PIN flow as Seerr. Plex accounts that aren't Seerr users
  are told to sign in to Seerr first, or to ask `ADMIN_NAME` to import them.
- **Admins** see everything: Add, Skip and Undo, the "Friends' requests" tab and the Scrape
  button.
- **Friends** see upcoming shows (minus ones you already have) with a **Request** button, plus
  "My requests". They can cancel a request until it's been filed.

## 🙋 Friends' requests

1. A request is held until TMDB and TheTVDB both list the show (and, for a new season, until
   TMDB lists that season). The requester is told it will be sent to Seerr once it's listed.
2. On each match pass (and right away when requested), held requests are checked. Once the
   show is listed, a Seerr request is created **under the requester's Seerr account**, for the
   missing seasons up to the announced one. Seerr applies their permissions and quotas:
   auto-approve, or waiting for an admin.
3. From then on, Seerr's normal notifications apply, just like a request made in Seerr.

Movies are usually filed right away, since TMDB lists movies when they're announced.

## ⚙️ How it works

1. **Scrape** (every 12 h)
   - Anime: every not-yet-released TV, TV short and ONA series on AniList, plus MyAnimeList
     entries AniList doesn't have.
   - TV: upcoming premieres from TMDB, read through Seerr. English-language by default
     (`TV_LANGUAGES`), with talk, news and soap shows left out. Japanese shows are skipped
     here because AniList covers anime better.
   - Movies: upcoming TMDB movies (through Seerr) and anime movies from AniList.
2. **Sort.** Each show is checked against Sonarr (or Radarr) when it's first found:
   - Already in your library: *covered*.
   - New seasons or sequels of things you already have: approved automatically
     (`AUTO_APPROVE_SEQUELS`).
   - Everything else gets a Discord DM if it's popular enough (`ANIME_MIN_POPULARITY_DM`,
     `MOVIE_MIN_POPULARITY_DM`). The rest is listed on the web page with Add and Skip.
   - The very first scrape puts everything in a *backlog* on the web page with one summary DM,
     instead of sending hundreds of DMs.
3. **Match** (every 3 h). Approved shows are matched to a TheTVDB id:
   - For anime, the community AniList→TVDB map
     ([Fribb/anime-lists](https://github.com/Fribb/anime-lists)) is used first.
   - Otherwise it searches Sonarr's TVDB lookup. Only an exact title match within a year of
     the premiere counts. Titles that are too short or mostly non-Latin are ignored. If the
     premiere year isn't known, TheTVDB must list the show as upcoming.
   - TMDB movies already have their id. Anime movies use the map's TMDB id, or an exact
     title + year search in Radarr.
4. **Hand over.** Matched items are served as Custom List import lists, and Sonarr/Radarr
   are asked to sync whenever something new is listed:
   - `/sonarr/anime.json`: anime root (`SONARR_ANIME_ROOT`), series type anime, tagged
     `SONARR_ANIME_TAG`.
   - `/sonarr/tv.json`: TV root (`SONARR_TV_ROOT`).
   - `/radarr/movies.json` (`RADARR_ROOT`) and, if `RADARR_KIDS_ROOT` is set,
     `/radarr/kids.json` for TMDB "Family" movies that aren't anime.
   - Once Sonarr/Radarr has it, it leaves the list, and the original DM gets an "✅ Added"
     reply.

## ✨ Extras

- **Drip-feed:** each list serves at most `DRIP_BATCH` (10) items, oldest first, and syncs
  every `DRIP_EVERY_MIN` (15) minutes while more are waiting. A big batch is added
  gradually instead of all at once.
- **Cancelled shows:** a tracked show that drops out of the upcoming feeds is checked on
  AniList/TMDB. If it was cancelled, it's hidden from friends, and anyone waiting on it is
  told.
- **✨ For you:** an optional tab and sort. Each person's match % comes from their own Plex
  history in Tautulli: genre fit (75%) and studio/network fit (25%), or at least 97% if they
  watched an earlier season. Libraries whose names contain `TASTE_EXCLUDE_LIBRARIES` (`kid`)
  are ignored.
- **Type labels (anime):** audience (Shōnen, Seinen…), premise (Isekai, Mecha…), vibe
  (Iyashikei…), origin and source material, from AniList tags and MAL genres. They can be
  filtered and searched, and hovering shows what each one means (`app/labels.py`).
- **English titles** are shown first, with all other names under the **AKA** badge.
- **Undo:** puts an item back where it was before the decision.
- A few easter eggs. 🔭

## 🏷️ Statuses

| Status | Meaning |
|---|---|
| `new` | Queued for a DM (or waiting on the page without Discord) |
| `pending` | DM sent, waiting for a reaction |
| `backlog` | Found on the very first run; web page only |
| `undecided` | A decision was undone; waiting on the web page |
| `quiet` | Below the DM threshold; web page only |
| `approved` | Wanted; waiting for TheTVDB/TMDB to list it |
| `listed` | On a Sonarr/Radarr list |
| `added` | Sonarr/Radarr has it |
| `covered` | You already had it |
| `skipped` | Declined |
| `cancelled` | The show was cancelled |
| `expired` | Approved, but it aired over 120 days ago and was never listed |

## 🛠️ Settings (environment)

| Variable | Default | |
|---|---|---|
| `PUBLIC_URL` | http://localhost:8790 | address Sonarr/Radarr use to reach Foreseerr |
| `SITE_URL` | http://localhost:8790 | address people open (used in messages and sign-in) |
| `ALLOWED_HOSTS` | localhost:8790 | host names sign-in may return to (comma-separated) |
| `LIST_KEY` | | **required** secret Sonarr/Radarr send to read the lists |
| `SONARR_URL`, `SONARR_API_KEY` | http://localhost:8989 | required |
| `SONARR_ANIME_ROOT` / `SONARR_TV_ROOT` | Sonarr's first root folder | |
| `SONARR_PROFILE` | 1 | quality profile id for both Sonarr lists |
| `SONARR_ANIME_TAG` | anime | tag for anime (created if missing; empty = none) |
| `SEERR_URL`, `SEERR_API_KEY` | http://localhost:5055 | required (`OVERSEERR_API_KEY` also works) |
| `RADARR_URL`, `RADARR_API_KEY` | http://localhost:7878 | enables movies (`MOVIES=false` turns them off) |
| `RADARR_ROOT` | Radarr's first root folder | |
| `RADARR_KIDS_ROOT` | | optional second list for TMDB "Family" movies |
| `RADARR_PROFILE` / `RADARR_MIN_AVAILABILITY` | 1 / inCinemas | |
| `MOVIE_MIN_POPULARITY` / `MOVIE_MIN_POPULARITY_DM` | 3 / 4 | TMDB popularity to track / to DM a movie |
| `MOVIE_EXCLUDE_GENRES` | Documentary,TV Movie | |
| `DISCORD_TOKEN`, `ADMIN_DISCORD_ID` | | approval DMs ([Discord](#-discord)) |
| `BOT_NAME` | | the bot's name, used in messages and on the page |
| `ADMIN_NAME` | the admin | who users are told to ask |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_LOGIN`, `SMTP_PASSWORD`, `SMTP_FROM` | port 587 | email for requesters without Discord |
| `TAUTULLI_URL`, `TAUTULLI_API_KEY` | http://localhost:8181 | enables the For you tab |
| `TASTE_MIN_MATCH` | 70 | match % needed for the For you tab |
| `TASTE_EXCLUDE_LIBRARIES` | kid | Plex libraries left out of taste profiles |
| `MAL_CLIENT_ID` | | optional MyAnimeList API client id (otherwise the Jikan API is used) |
| `ANIME_MIN_POPULARITY_DM` | 3000 | AniList popularity needed for a DM |
| `ANIME_FORMATS` | TV,TV_SHORT,ONA | |
| `TV_MIN_POPULARITY` | 3 | TMDB popularity needed to track a TV show |
| `TV_LANGUAGES` | en | comma-separated original languages |
| `TV_EXCLUDE_GENRES` | Talk,News,Soap | |
| `AUTO_APPROVE_SEQUELS` | true | |
| `DRIP_BATCH` / `DRIP_EVERY_MIN` | 10 / 15 | drip-feed size and interval |
| `DMS_PER_TICK` | 1 | DMs sent per 5-minute tick |
| `SCRAPE_EVERY_MIN` / `MATCH_EVERY_MIN` | 720 / 180 | |
| `SESSION_DAYS` | 30 | |
| `APP_NAME` | Foreseerr | |
| `WEB_PORT` | 8790 | |
| `DB_PATH` | /data/watch.db | |
| `DRY_RUN` | false | no DMs and no Sonarr/Radarr changes |
| `KUMA_PUSH_URL` | | optional Uptime Kuma push monitor |

## 🧪 Tests

```sh
python -m unittest discover -s tests -t .
```

The tests never touch the network.

## ☕ Support

Foreseerr is free and always will be. If it saves you from hunting down shows months after
they were announced, you can buy me a coffee:

<p>
  <a href="https://ko-fi.com/openmindgaming"><img src="https://ko-fi.com/img/githubbutton_sm.svg" alt="Support me on Ko-fi"></a>
</p>

## 📄 License

MIT

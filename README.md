# XrayDB

Pause a film or show and see which actors are in the picture, and whom they play.

![A paused scene in a café. Both faces have a frame, and two cards say who the actors are and whom they play.](docs/scene.png)

This is the server. You host it, your app sends it a small picture, and it answers who's in it: a photo, the name and the role of everybody.

**The design is all yours.** The answer is only text and the addresses of pictures, and your app shows them its own way. When X-Ray learns something new, it comes in the same answer, so your app needs no update.

All servers also share what they find. If somebody anywhere already paused at that scene, your app can show the names at once.

In anime it knows the drawn characters, and who speaks them.

In true stories it can also tell your app who the real people were. You decide whether your app shows them.

**[Start the server](#start-the-server) · [Build it into your app](#build-it-into-your-app) · [Anime](#anime) · [True stories](#true-stories) · [For an app with many users](#for-an-app-with-many-users) · [The shared list](#the-shared-list) · [Settings](#settings) · [Privacy](#privacy) · [Rules](#rules)**

## Start the server

Two processor cores, 1 GB of free memory and 1.2 GB of disk are enough. It runs on Intel, AMD and ARM machines and needs no graphics card.

1. Get a free API key from [TMDB](https://www.themoviedb.org/settings/api). That's where the cast of films comes from, and pictures from the film itself, so the server also knows people in costume or make-up. Without it the server still works, but films show far fewer people: *Knives Out* has 11 instead of 31.
2. Save this as `docker-compose.yml`, with your key in it, and run `docker compose up -d`:

```yaml
services:
  xray:
    image: ghcr.io/xraydb/xraydb:1
    restart: unless-stopped
    ports: ["8791:8791"]
    volumes: ["xray:/data"]
    environment:
      TMDB_KEY: "your key"
      SHARE_LISTS: "true"
volumes:
  xray: {}
```

3. Open `http://192.168.1.20:8791/api/health` with the address of your own server. If it says `"ok": true`, `http://192.168.1.20:8791/api` is the address for your app.
4. Try it with a screenshot of any film. Put the film's own IMDb number in, and your server's address:

```sh
(printf '{"ids": {"Imdb": "tt0120737"}, "image": "'; base64 < scene.jpg; printf '"}') |
  curl -d @- http://192.168.1.20:8791/api/look
```

If you'd rather build it yourself, clone this repository and use `build: .` instead of `image:`.

**Updates:** `docker compose pull && docker compose up -d` gets the newest version. To do that by itself every night, type `crontab -e` and add this line, with your own folder:

```sh
0 5 * * * cd /home/me/xray && docker compose pull -q && docker compose up -d
```

## Build it into your app

There's one request, `POST /look` to your server's address. It says what's playing and at which second:

```jsonc
{
  "ids": { "Tvdb": "75760" }, "season": 1, "episode": 2,
  "length": 1320,                    // how long the video is, in seconds
  "at": 300.0,                       // where it's paused
  "pictures": [                      // none at first
    { "at": 300.0, "image": "/9j/4AAQSkZJRgABAQ…" }
  ],
  "language": "en"
}
```

The answer says what there is to show, and what your app does next:

```jsonc
{
  "heading": "In this scene",
  "cards": [
    {
      "picture": "https://…", "name": "Josh Radnor", "line": "Ted Mosby", "ids": { "Tmdb": "144009" }, "box": [652, 151, 57, 146],
      "buttons": [{ "name": "That's not them", "send": { "report": "5f0c…" } }]
    }
  ],
  "credit": "Cast: TMDB, TVmaze",
  "next": { "pictures": [296.0, 304.0], "width": 1600, "wait": 2 }
}
```

### What your app does

1. **The video starts:** send the request without `at` and `pictures`. The server gets ready then.
2. **Somebody pauses, or opens X-Ray:** send it with `at` and show the answer. If somebody paused around there before, you have the names already.
3. **As long as the answer has `next`,** do what it says and ask again: wait so many seconds, and add the `pictures` from those seconds of the video, so many pixels wide. Each answer replaces the cards from before. No `next` means it's done. Also stop when the video plays on.

That's why your app needs no rules of its own and no updates when they change. The first `next` asks for the paused picture, the second one mostly for two from a few seconds before and after, because whoever looks away now faces the camera then. And if four others looked at the same moment before, your app mostly doesn't even take a picture: the names come from the list, and there's no `next`.

This is all of it, in JavaScript. `picture` and `draw` are yours: one gives a JPEG of the video at that second, so many pixels wide, as base64 text. The other shows the answer.

```js
// Your server, and a second one if you want: it's asked if the first one doesn't answer or is busy
const servers = ["http://192.168.1.20:8791/api"];

async function look(question) {
  for (const server of servers) {
    try {
      const answer = await fetch(server + "/look", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(question),
        signal: AbortSignal.timeout(20000),
      });
      const told = await answer.json();
      if (told.hint) console.log(told.hint); // for you, not for your users
      if (answer.ok) return { ...told, server };
    } catch {
      // it doesn't answer: the next one
    }
  }
}

// The video starts
const video = { ids: { Tvdb: "75760" }, season: 1, episode: 2, length: 1320, language: "en" };
look(video);

// Somebody pauses. If they press a button on a card: the same again, with what the button has in send
async function show(at, pictures = [], send = {}) {
  for (let i = 0; i < 20; i++) {
    const told = await look({ ...video, at, pictures, ...send });
    if (!told) return;
    draw(told);
    if (!told.next) return;
    await new Promise(done => setTimeout(done, 1000 * (told.next.wait ?? 0)));
    for (const second of told.next.pictures ?? []) {
      pictures.push({ at: second, image: await picture(second, told.next.width) });
    }
  }
}
```

It needs version 1.3 of the server or a newer one. `/health` says which one it is.

### What to show, in your own design

A row, a list or a whole page, round or square photos, your own fonts and colours: that's up to you. The answer only has the content, in the language you asked for. `heading` belongs above the cards and `credit` in a small line below. If there are no cards, `heading` is a sentence for the viewer.

| On a card | What it is |
| --- | --- |
| `picture` | If it starts with `/`, it's on your server: put its address in front. Can be empty. |
| `name`, `line` | The actor and the role |
| `note` | Small print that belongs next to the picture, such as who took it |
| `small` | A second picture, for the corner |
| `open` | What pressing the card shows: a `heading`, a `picture` and more `cards`. Without it, `ids` can lead to that actor's page in your app: it has their number at TMDB. |
| `buttons` | Put them into a menu, or below the opened card. If somebody presses one, send the same request again with what's in `send`, and show the new cards. |
| `box` | Where the face is: left, top, width and height, in thousandths of the picture |
| `page` | A web page about them |

Only `picture` and `name` are always there. Ignore what you don't know, because that's how new things come later.

X-Ray isn't always sure, for example when somebody turns away. Then the card has the face from the scene with a "?" on it, and `open` has that face and the photos of whoever it could be. Show them side by side and big: people compare faces, they don't know every name. If you'd rather draw the "?" yourself, `maybe` below has the face without it.

### What to send

| You send | What it is |
| --- | --- |
| `ids` | The title's number at `Imdb`, `Tvdb` or `Tmdb`. One is enough. Jellyfin calls them `ProviderIds`, and you can pass those on as they are. |
| `season`, `episode` | Only for shows, with the numbers of the show in `ids`. In Jellyfin the show is the item in `SeriesId`. If you only have the numbers of the episode itself, its IMDb number is enough, as long as the server has a `TMDB_KEY`. |
| `length` | How long the video is, in seconds. Another cut has other times, so you only get what fits. |
| `at` | The second where it's paused, as exact as you can: that's how it gets onto the list |
| `pictures` | The pictures you have so far, each with the second it really shows. If your player can't take one, send only its `at`, so the server knows. |
| `language` | `en`, `de`, `es`, `fr`, `it`, `pt` or `hi` |
| `real` | `true` if your app shows the real people, see [True stories](#true-stories) |
| `people` | Films only, if your app knows them: the names of the main actors. The first answer in a film nobody watched yet is quicker then. |

If something could be better, such as a small picture, the answer has a `hint`. It's for you, not for your users.

### If you'd rather make everything yourself

The same answer also has the raw data. An app that uses it has to be updated for new things.

| You get | What it is |
| --- | --- |
| `people` | Who's in the paused picture, with `name`, `role`, `photo`, `ids`, `box` and `report`. `sure` is `false` if it's only a maybe. Before there is a picture: whom others found there, up to 5 seconds away. |
| `maybe` | Faces it isn't sure about: `photo` with the "?" on it, `face` without it, `box`, `report`, and `options`, the people it could be |
| `around` | Others in the same scene, with the second they were found at |
| `faces` | How many faces there are. If that's more than the names, somebody isn't in the cast or can't be seen well. |
| `empty` | `true` if there's nothing to see in the picture, as with copy-protected video, or if you couldn't take one. Then `people` are those others found there. |
| `more` | `true` if somebody has no name yet and it's still learning the faces of the cast |
| `tmdb` | `true` if some of it is from TMDB. Then your app has to say so, see [Rules](#rules). |
| `voices` | `true` for cartoons: nobody to see, only drawn characters in an [anime](#anime) |

If somebody says that's not them, send the same request again with their `report`. For that home, X-Ray doesn't give that face this name any more. If a second home says so at least ten minutes later, it counts for everybody. It's just as real while you're testing: if you report a right name, you won't see it in that title again until two days after it was last watched.

### Taking the picture

The server says how wide it should be. That's 1600 pixels now, and as a JPEG of quality 80 it has about 80 to 160 KB. With 640 it misses more people, because small faces get too small. More than 1600 doesn't find anybody else, and the answer takes just as long with every size. Take the video itself, without your buttons over it.

The two from a few seconds before and after are worth it: in 174 pauses in 16 films and shows, the paused picture alone named 39 % of the people in the scene, and all three together 76 %. The video on the screen shouldn't move for them:

- **ExoPlayer, Media3:** [`FrameExtractor`](https://developer.android.com/media/media3/inspector/extract-frames) gives a `Bitmap` of any second, and `presentationTimeMs` is the second it's really from. That one belongs into `at`.
- **mpv:** a second, invisible player can take them.

Both open the video a second time, and that can hang. Your users bring their own videos, and if those come through Cloudflare, their server can stop answering for about two minutes after a pause. You can't change that from your app, so give up on these two after a few seconds and send only their `at`. If a user asks why: in their own Cloudflare, they can turn off **HTTP/2 to Origin** for their domain (Speed > Settings > Protocol Optimization).

The paused picture doesn't need any of that. Take it from the screen, as in this table, and not by opening the video again. Then it's exactly what the viewer sees, and nothing has to load:

| Player | How |
| --- | --- |
| ExoPlayer, Media3 | `PixelCopy.request` on the SurfaceView, or `getBitmap()` of a TextureView |
| mpv | The command `screenshot-raw video` |
| VLC | `libvlc_video_take_snapshot` |
| AVPlayer | `AVPlayerItemVideoOutput.copyPixelBuffer` |
| In a browser | Draw the `<video>` onto a canvas, then `toDataURL("image/jpeg")` |

The first picture of a title nobody watched yet can take a few seconds, because the server has to learn its faces. After that it's a fraction of a second.

### Errors

`error` says what's wrong, and `hint` what to do about it.

| Answer | What it means |
| --- | --- |
| `400` | Something in the request is wrong |
| `403` | The key in the address is wrong, or a web page asked that isn't in `WEB_APPS`. A browser calls that a CORS error. |
| `404` | There's nothing at this address |
| `429` | Too often from one home. Wait a few seconds. |
| `503` | Too many people at once. Try again in a moment, or ask your second server. |

### The whole cast

For everybody who plays in a title, and all places where somebody was found, ask `POST /cast` with the same `ids`, `season`, `episode` and `length`:

```jsonc
{
  "title": "9f2c41d08be7a6f35c1e0b7d2a94c6e8",
  "people": [{ "name": "Josh Radnor", "role": "Ted Mosby", "photo": "https://…", "ids": { "Tmdb": "144009" } }],
  "spots": [[1320, 300.0, ["Josh Radnor"], 2]],
  "more": false,
  "tmdb": true
}
```

| You get | What it is |
| --- | --- |
| `spots` | Length of the video, second, names, and how many servers looked |
| `more` | `true` while it is still finding out who else plays in it. Ask again a few seconds later. |
| `title` | Before version 1.3, `/look` needed this instead of `ids`. That still works. If the server doesn't know it any more, it answers `404`, and you ask `/cast` again. |

## Anime

Pause an anime, and the cards are the drawn characters: their picture, their name, and who speaks them. A card opens that actor. If your app draws the `cards` and does what `next` says, there's nothing to change.

It names nearly everybody in popular shows and more than half in less-known ones: 132 of 209 characters who could be seen clearly, in 348 pauses of 29 anime. Between 1 and 5 of 100 names were wrong, depending on the pictures.

It's about as quick as with real people. Only the first pause in an anime nobody watched yet can take 5 to 40 seconds, because your server first has to see what everybody looks like. If your app sends its first request when the video starts, that's mostly done before anybody pauses.

| You can also send | What it is |
| --- | --- |
| `audio` | The language your viewer hears, such as `en` or `eng`. The cards name the voices of that language then, if AniList has them. Otherwise it's the language the anime was made in. |

| In the raw data | What it is |
| --- | --- |
| `anime` | `true` if it's one it knows. `voices` is `true` as well, so an app that knows nothing about anime goes on as in every cartoon. |
| `characters` | On each of the `people`, who are the actors here: whom of theirs you see, with `id` at AniList, `name`, `picture`, `box` and `report` |
| `voice` | The language of these voices |

- Your server asks [AniList](https://anilist.co) who the characters are, and only for an anime somebody watches. Their pictures are only in memory, and your app gets them from your server.
- Nothing of an anime goes onto the shared list: a drawn face is found again just as quickly.
- `ANIME: "0"` turns it off. It also stays off if the container may use less than 1 GB of memory.

## True stories

The captain in *Titanic* was a real person, and so was Molly Brown. If your app wants to show who they were, add this to the request:

```json
{ "real": true, "language": "en" }
```

Without it nothing changes, so every app decides for itself. With it, the card of whoever plays somebody who lived has their photo as `small`, and opens with both of them side by side. How it ended is only on it when the film is nearly over. The raw data has one more field in `people`:

```jsonc
{
  "name": "Bernard Hill", "role": "Captain Smith", "photo": "https://…",
  "real": {
    "name": "Edward Smith",
    "about": "Captain of the RMS Titanic",
    "born": 1850,
    "photo": "https://thumb.wikimedia.org/…",
    "by": "New York Times, Public domain",
    "page": "https://en.wikipedia.org/wiki/Edward_Smith_(sea_captain)",
    "ending": { "about": "", "died": 1912 }
  }
}
```

| You get | What it is |
| --- | --- |
| `about` | Who that was, in one line. It doesn't give the end away. Can be empty. |
| `born` | The year, or `null`. Negative before Christ. |
| `photo`, `by` | Can be empty. `by` says who took it and under which licence. Show that with the photo. |
| `page` | Their page in Wikipedia, in your language if there is one |
| `ending` | The year they died, and sometimes a line that says how it ended. Only show this when the film is over, or if somebody asks for it. |

- The first time somebody watches a true story, it can take a minute until the real people are there. Until then the answers come without them.
- For a few sentences about somebody, replace `/wiki/` in `page` with `/api/rest_v1/page/summary/` and take `extract` from the answer. It tells their whole life, so that's also something for the end.
- Load three of these photos at a time, with your app's name as the `User-Agent`. Wikimedia refuses more at once, and it refuses the standard name that okhttp and Java send.

## For an app with many users

You can run one server for everybody who uses your app. It has to be reachable from outside then:

1. Put it behind https with a proxy such as Caddy, nginx or Traefik.
2. Set `KEY`. The address for your app is `https://xray.example.com/api/KEY` then, and without the key nobody gets an answer. If several apps use your server, give each its own: `KEY: "My Player: key-one, Other App: key-two"`. Open `/health` with the first key to see how many homes, pictures and finds came from each app, under `nobody` why nobody was found in the other pictures, and under `trouble` what went wrong in the last seven days, such as black or small pictures. With another key you only see that app's own numbers.
3. Set `PROXY_HEADER` to the header in which your proxy says who is asking, usually `X-Forwarded-For`. Each home may ask 60 times a minute. One pause takes about three requests, and up to ten in a title nobody watched yet.
4. Make sure nobody gets around the proxy: write `ports: ["127.0.0.1:8791:8791"]` if it runs on the same machine.

| Server | People watching at the same time |
| --- | --- |
| 2 ARM cores, 1.5 GB of memory (`READERS: "1"`, `THREADS: "2"`) | about 900 |
| 16 cores, 4 GB of memory (`READERS: "4"`, `THREADS: "4"`) | about 3,300 |

That's worked out from how many pictures they can look at, with 6 pauses an hour and 3 pictures for each.

It's also nice if people can type in the address of their own server. Then their pictures stay in their house.

## The shared list

With `SHARE_LISTS: "true"` your server sends what it finds to the shared list and gets what all others found. It does that by itself at `https://xraydb.com/api`, so there's nothing to set up: a find goes out within a few seconds, and what others found comes in when somebody watches that title, at most every 15 minutes. With `"false"` nothing goes out and nothing comes in, and your server keeps a list of its own. If you turn sharing on later, the list also gets what your server found before.

| On the list | Never on the list |
| --- | --- |
| The number of the film or episode | Pictures |
| The second, and the length of the video | Faces, not even as numbers |
| The names of the actors there | Who watched, when or where |

One look is enough to put a name on the list. Whoever pauses there next sees it, and their server looks at the picture too. From then on a name needs at least half of the servers that looked. If it's exactly half, the newest look decides. After four looks at the same moment that's enough: only one in ten still looks there, in case a newer version finds more.

So that nobody can poison the list:

- A server only shows names that are in the cast of that title, and it checks every name with its own look.
- What a new server finds shows up at once, but it can't change or remove what established servers found.
- If established servers contradict it too often, everything it sent disappears and it can't add anything.
- If they agree with it often enough, in several titles, it's established too.

## Settings

| Name | Normally | What it does |
| --- | --- | --- |
| `TMDB_KEY` | none | Your key from TMDB, for the cast of films and for guests in shows. Their rules ask for permission before their data is used together with machine learning, so ask them. |
| `SHARE_LISTS` | `true` | See [the shared list](#the-shared-list) |
| `KEY` | none | Something nobody can guess that has to be in the address, as in `https://xray.example.com/api/KEY`: 8 to 64 letters, numbers, `-` or `_`. More than one: `My Player: key-one, Other App: key-two` |
| `WEB_APPS` | none | Only for apps that run in a browser: their addresses, with commas between them, such as `https://jellyfin.example.com` |
| `PER_HOME` | `60` | How often one home may ask in a minute. `0` is no limit. |
| `PROXY_HEADER` | none | Behind a proxy: the header with the visitor's address, such as `X-Forwarded-For` |
| `ANIME` | `1` | The drawn characters in an [anime](#anime). With `0` it's a cartoon like every other, and AniList is never asked. |
| `READERS` | `1` | How many pictures it can look at together. Each one more takes about 350 MB of memory. |
| `THREADS` | `2` | How many processor cores it may use for a picture |
| `CONTACT` | none | A web page or an address where Wikidata can reach you. It answers 200 questions a minute then instead of 10, which helps if your users watch many different films. |

## Privacy

- Your server throws a picture away as soon as it has looked at it, and it doesn't keep who asked. Only if it isn't sure about somebody, the cut-out of that face stays in memory for ten minutes, so your app can show it. The faces of a picture stay for two minutes, as numbers, because apps often send the same one again.
- The faces of a cast are only in memory, as numbers, and gone two days after somebody last watched the title. They come from photos of the actors and from pictures of the film or show at TMDB and TVmaze.
- The shared list doesn't keep addresses or times of day. It marks every look, so a server counts once and a bad one can be locked out. The mark is different in every title, so it doesn't show what else somebody watches.
- To know the cast, your server asks TMDB, TVmaze, Wikidata and Wikimedia, and a subtitle site to learn which characters are mentioned. For an anime it also asks AniList.

It only compares a face with the cast of that one title, so it can't tell you who a stranger is. If you run it for other people, look up what the law in your country says about recognising faces.

## Rules

- Free for everything that doesn't earn money, see [LICENSE](LICENSE). If your app does, ask first.
- Name the sources in your app. `credit` has the right words for it: "Cast: TVmaze" for shows, "Cast: Wikidata, photos: TVmaze" for films. For an anime it adds "Characters: AniList". If it says "Cast: TMDB, TVmaze", or if the answer has `"tmdb": true`, your app also needs [their logo](https://www.themoviedb.org/about/logos-attribution) and this sentence: "This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."
- If you show the real people: "Wikidata, photos: Wikimedia", with `by` next to each photo, and "Text: Wikipedia" for their text.
- There's no guarantee that a name is right or that the shared list is always there.

The models that find and compare faces were made by others, and each has its own licence: [models/LICENSES.md](models/LICENSES.md).

XrayDB is an independent project and has nothing to do with Amazon or its X-Ray.

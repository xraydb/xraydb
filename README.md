# XrayDB

Pause a film or show and see which actors are in the picture, and whom they play.

![A paused scene in a café. Both faces have a frame, and two cards say who the actors are and whom they play.](docs/scene.png)

This is the server. You host it, your app sends it one small picture, and it answers with the names, the roles, a photo of everybody and where each face is. How that looks in your app is up to you.

All servers also share what they find. If somebody anywhere already paused at that scene, your app can show the names at once.

In true stories it can also tell your app who the real people were. You decide whether your app shows them.

**[Start the server](#start-the-server) · [Build it into your app](#build-it-into-your-app) · [Names at once](#names-at-once) · [True stories](#true-stories) · [A second server as a fallback](#a-second-server-as-a-fallback) · [For an app with many users](#for-an-app-with-many-users) · [The shared list](#the-shared-list) · [Settings](#settings) · [Privacy](#privacy) · [Rules](#rules)**

## Start the server

Two processor cores, 1 GB of free memory and 700 MB of disk are enough. It runs on Intel, AMD and ARM machines and needs no graphics card.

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

If you'd rather build it yourself, clone this repository and use `build: .` instead of `image:`.

## Build it into your app

Two requests to your server's address, both `POST` with JSON:

- `/cast` when a video starts, or when somebody pauses: who plays in it
- `/look` with a small picture of the paused video: who's in it

### Who plays in it

Send the numbers your media server has for the title. Jellyfin calls them `ProviderIds`, and you can pass those on as they are. One is enough.

```jsonc
// POST /cast
{ "ids": { "Imdb": "tt0120737" }, "length": 10700 }
```

For an episode, send the numbers of the show, with season and episode:

```json
{ "ids": { "Tvdb": "75760" }, "season": 1, "episode": 2, "length": 1320 }
```

The answer:

```jsonc
{
  "title": "9f2c41d08be7a6f35c1e0b7d2a94c6e8",
  "people": [{ "name": "Josh Radnor", "role": "Ted Mosby", "photo": "https://…" }],
  "spots": [[1320, 300.0, ["Josh Radnor"], 2]],
  "more": false
}
```

| You send | What it is |
| --- | --- |
| `ids` | `Imdb`, `Tvdb` or `Tmdb` |
| `season`, `episode` | Only for shows |
| `length` | How long the video is, in seconds. Another cut has other times, so you only get what fits. |
| `people` | Films only, if your app knows them: the names of the main actors. The first answer in a film nobody watched yet is quicker then. |
| `now` | `true` if somebody is waiting for the names |
| `real`, `language` | Only if your app shows the real people, see [True stories](#true-stories) |

| You get | What it is |
| --- | --- |
| `title` | Goes with every picture of this video |
| `people` | The whole cast. `photo` can be empty. |
| `spots` | Where somebody paused before: length of the video, second, names, and how many servers looked |
| `more` | `true` while it is still finding out who else plays in it. Ask again a few seconds later. |
| `tmdb` | `true` if some of it is from TMDB. Then your app has to say so, see [Rules](#rules). |
| `voices` | `true` for cartoons: nobody to see |

### Who's in the picture

```jsonc
// POST /look
{
  "title": "9f2c41d08be7a6f35c1e0b7d2a94c6e8",
  "image": "/9j/4AAQSkZJRgABAQ…",
  "at": 300.0,
  "length": 1320
}
```

`image` is a JPEG as base64 text. `at` is the second it shows, as exact as you can: that's how it gets onto the list. The answer:

```jsonc
{
  "people": [
    {
      "name": "Josh Radnor", "role": "Ted Mosby", "photo": "https://…",
      "sure": true, "chance": 1.0, "box": [652, 151, 57, 146]
    }
  ],
  "faces": 2,
  "more": false
}
```

| You get | What it is |
| --- | --- |
| `sure` | `false` means maybe. Say so in your app, or leave that person out. |
| `box` | Where the face is: left, top, width and height, in thousandths of the picture |
| `faces` | How many faces there are. If that's more than the names, somebody isn't in the cast or can't be seen well. |
| `more` | `true` while it is still learning the faces of this cast. Send the same picture again after two seconds. |

### Taking the picture

1600 pixels wide is best, about 80 to 160 KB. With 640 it misses more people, because small faces get too small. More than 1600 doesn't find anybody else, and the answer takes just as long with every size. Take the video itself, without your buttons over it.

One picture only shows who faces the camera right then. So send two more, from 4 seconds before and 4 seconds after, each with its own `at`, and add the people from them. In 174 pauses in 16 films and shows, the paused picture alone named 39 % of the people in the scene, and all three together 76 %. In mpv a second, invisible player can take these pictures, so the video on the screen doesn't move.

| Player | How |
| --- | --- |
| ExoPlayer, Media3 | `PixelCopy.request` on the SurfaceView, or `getBitmap()` of a TextureView |
| mpv | The command `screenshot-raw video` |
| VLC | `libvlc_video_take_snapshot` |
| AVPlayer | `AVPlayerItemVideoOutput.copyPixelBuffer` |
| In a browser | Draw the `<video>` onto a canvas, then `toDataURL("image/jpeg")` without the part up to the comma |

Copy-protected video gives black pictures. There you can still show what others found.

### Errors

| Answer | What to do |
| --- | --- |
| `400` | Something in the request is wrong. `error` says what. |
| `403` | A web page asked that isn't in `WEB_APPS`. |
| `404` | The server doesn't know this `title` any more. Ask `/cast` again. |
| `429` | Too often from one home. Wait a few seconds. |
| `503` | Too many people at once. Try again in a moment. |

The first picture of a title nobody watched yet can take a few seconds, because the server has to learn its faces. After that it's a fraction of a second.

## Names at once

If somebody paused around the same second before, you don't have to wait. Show the names from `spots` right away, send your picture anyway, and correct what you show when the answer comes. That answer also corrects the list for the next person.

```js
const server = "http://192.168.1.20:8791/api";

async function ask(path, body) {
  const answer = await fetch(server + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const told = await answer.json();
  if (!answer.ok) throw new Error(told.error);
  return told;
}

// When the video starts
const length = 1320;
const cast = await ask("/cast", {
  ids: { Tvdb: "75760" }, season: 1, episode: 2, length,
});

// When somebody pauses
async function paused(second, jpeg) {
  const near = cast.spots
    .filter(([, at]) => Math.abs(at - second) <= 5)
    .sort((a, b) => Math.abs(a[1] - second) - Math.abs(b[1] - second));
  const names = new Set(near.flatMap(([, , names]) => names));
  if (names.size) show(cast.people.filter(p => names.has(p.name)));

  const { people } = await ask("/look", {
    title: cast.title, image: jpeg, at: second, length,
  });
  show(people);
}
```

## True stories

The captain in *Titanic* was a real person, and so was Molly Brown. If your app wants to show who they were, add this to both requests:

```json
{ "real": true, "language": "en" }
```

Without it nothing changes, so every app decides for itself. With it, whoever plays somebody who lived has one more field in `people`:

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

## A second server as a fallback

Your app can know two servers. If the first one doesn't answer or is busy, it asks the second. A `title` only means something to the server that gave it, so after a switch it's always `/cast` first:

```js
const servers = [
  "https://xray.example.com/api/KEY",
  "https://xray-backup.example.com/api/KEY",
];

async function ask(server, path, body) {
  const answer = await fetch(server + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  if (answer.status >= 500) throw new Error("gone or busy");
  return { status: answer.status, ...(await answer.json()) };
}

// What /cast said, for each server and title
const casts = new Map();
async function castFrom(server, about) {
  const key = server + JSON.stringify(about);
  if (!casts.has(key)) casts.set(key, await ask(server, "/cast", about));
  return casts.get(key);
}

// about: what /cast needs. picture: { image, at, length }
async function look(about, picture) {
  for (const server of servers) {
    try {
      for (let again = 0; again < 2; again++) {
        const { title } = await castFrom(server, about);
        const told = await ask(server, "/look", { title, ...picture });
        if (told.status !== 404) return told;
        casts.clear(); // it has forgotten the title, so once more
      }
    } catch {
      // gone or busy: the next one
    }
  }
  return null;
}
```

## For an app with many users

You can run one server for everybody who uses your app. It has to be reachable from outside then:

1. Put it behind https with a proxy such as Caddy, nginx or Traefik.
2. Set `KEY`. The address for your app is `https://xray.example.com/api/KEY` then, and without the key nobody gets an answer. If several apps use your server, give each its own: `KEY: "My Player: key-one, Other App: key-two"`. Open `/health` with the first key to see how many homes, pictures and finds came from each app. With another key you only see that app's own numbers.
3. Set `PROXY_HEADER` to the header in which your proxy says who is asking, usually `X-Forwarded-For`. Each home may ask 30 times a minute.
4. Make sure nobody gets around the proxy: write `ports: ["127.0.0.1:8791:8791"]` if it runs on the same machine.

| Server | People watching at the same time |
| --- | --- |
| 2 ARM cores, 1.5 GB of memory (`READERS: "1"`, `THREADS: "2"`) | about 1,400 |
| 16 cores, 4 GB of memory (`READERS: "4"`, `THREADS: "4"`) | about 5,000 |

That's worked out from how many pictures they can look at, with 6 pauses an hour and 2 pictures for each.

It's also nice if people can type in the address of their own server. Then their pictures stay in their house.

## The shared list

With `SHARE_LISTS: "true"` your server sends what it finds to the shared list and gets what all others found. It does that by itself at `https://xraydb.com/api`, so there's nothing to set up: a find goes out within a few seconds, and what others found comes in when somebody watches that title, at most every 15 minutes. With `"false"` nothing goes out and nothing comes in, and your server keeps a list of its own. If you turn sharing on later, the list also gets what your server found before.

| On the list | Never on the list |
| --- | --- |
| The number of the film or episode | Pictures |
| The second, and the length of the video | Faces, not even as numbers |
| The names of the actors there | Who watched, when or where |

One look is enough to put a name on the list. Whoever pauses there next sees it, and their server looks at the picture too. From then on a name needs at least half of the servers that looked. If it's exactly half, the newest look decides.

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
| `PER_HOME` | `30` | How often one home may ask in a minute. `0` is no limit. |
| `PROXY_HEADER` | none | Behind a proxy: the header with the visitor's address, such as `X-Forwarded-For` |
| `READERS` | `1` | How many pictures it can look at together. Each one more takes about 350 MB of memory. |
| `THREADS` | `2` | How many processor cores it may use for a picture |
| `CONTACT` | none | A web page or an address where Wikidata can reach you. It answers 200 questions a minute then instead of 10, which helps if your users watch many different films. |

## Privacy

- Your server throws a picture away as soon as it has looked at it, and it doesn't keep who asked.
- The faces of a cast are only in memory, as numbers, and gone two days after somebody last watched the title. They come from photos of the actors and from pictures of the film or show at TMDB and TVmaze.
- The shared list doesn't keep addresses or times of day. It marks every look, so a server counts once and a bad one can be locked out. The mark is different in every title, so it doesn't show what else somebody watches.
- To know the cast, your server asks TMDB, TVmaze, Wikidata and Wikimedia, and a subtitle site to learn which characters are mentioned.

It only compares a face with the cast of that one title, so it can't tell you who a stranger is. If you run it for other people, look up what the law in your country says about recognising faces.

## Rules

- Free for everything that doesn't earn money, see [LICENSE](LICENSE). If your app does, ask first.
- Name the sources in your app: "Cast: TVmaze" for shows, "Cast: Wikidata, photos: TVmaze" for films. If the answer has `"tmdb": true`, it's "Cast: TMDB, TVmaze", with [their logo](https://www.themoviedb.org/about/logos-attribution) and this sentence: "This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."
- If you show the real people: "Wikidata, photos: Wikimedia", with `by` next to each photo, and "Text: Wikipedia" for their text.
- There's no guarantee that a name is right or that the shared list is always there.

The models that find and compare faces were made by others, and each has its own licence: [models/LICENSES.md](models/LICENSES.md).

XrayDB is an independent project and has nothing to do with Amazon or its X-Ray.

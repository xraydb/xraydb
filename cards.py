"""What an app shows, in its own design: this is only text and the addresses of pictures. It shows whatever cards there are and opens what a card has to open, so it needs no
update when X-Ray learns something new.

    heading   a line above the cards, or a sentence for the viewer if there are none
    cards     [{picture, name, line, note, small, ids, box, page, open, buttons}]: note is small print that belongs to the picture, small a second picture
              for the corner, page a web page about them, open is what pressing the card shows: {heading, picture, cards}. buttons are [{name, send}]: if
              somebody presses one, the app asks the same again with what is in send, and shows the new cards. Only picture and name are always there.
    credit    where the cast is from, for a small line below

In an anime a card is a character: its picture and name, in line who speaks it, and it opens that actor's ordinary card.

A picture that starts with / is on this server. The texts are in the app's language, if it is one of these."""

WORDS = {
    "en": dict(
        scene="In this scene",
        maybe="{name}?",
        wrong="That's not them",
        none="None of them",
        could="Could be",
        looking="Looking who's there…",
        nobody="I can't see a face well enough here.",
        stranger="There's a face, but I don't know whose. It may not be in the cast list.",
        voices="The actors only lend their voices here.",
        drawn="I don't recognise anybody here.",
        anilist="Characters: AniList",
        closed="This video doesn't give pictures.",
        unknown="I don't know who plays in this.",
        real="The real one",
        born="Born {y}",
        bc="{y} BC",
        photo="Photo: {by}",
        tmdb="Cast: TMDB, TVmaze",
        tv="Cast: TVmaze",
        film="Cast: Wikidata, photos: TVmaze",
        wiki="Wikidata, photos: Wikimedia",
    ),
    "de": dict(
        scene="In dieser Szene",
        maybe="{name}?",
        wrong="Das ist jemand anderes",
        none="Keiner davon",
        could="Könnte sein",
        looking="Mal sehen, wer da ist…",
        nobody="Hier ist kein Gesicht gut genug zu sehen.",
        stranger="Da ist ein Gesicht, aber ich weiß nicht, wem es gehört.",
        voices="Hier leihen die Schauspieler nur ihre Stimmen.",
        drawn="Hier erkenne ich niemanden.",
        anilist="Figuren: AniList",
        closed="Dieses Video liefert keine Bilder.",
        unknown="Ich weiß nicht, wer hier mitspielt.",
        real="In echt",
        born="Geboren {y}",
        bc="{y} v. Chr.",
        photo="Foto: {by}",
        tmdb="Besetzung: TMDB, TVmaze",
        tv="Besetzung: TVmaze",
        film="Besetzung: Wikidata, Fotos: TVmaze",
        wiki="Wikidata, Fotos: Wikimedia",
    ),
    "es": dict(
        scene="En esta escena",
        maybe="¿{name}?",
        wrong="No es esta persona",
        none="Ninguno de ellos",
        could="Podría ser",
        looking="Mirando quién aparece…",
        nobody="Aquí no se ve bien ninguna cara.",
        stranger="Hay una cara, pero no sé de quién es. Quizá no esté en el reparto.",
        voices="Aquí los actores solo ponen la voz.",
        drawn="Aquí no reconozco a nadie.",
        anilist="Personajes: AniList",
        closed="Este vídeo no da imágenes.",
        unknown="No sé quién actúa en este título.",
        real="En la vida real",
        born="Nació en {y}",
        bc="{y} a. C.",
        photo="Foto: {by}",
        tmdb="Reparto: TMDB, TVmaze",
        tv="Reparto: TVmaze",
        film="Reparto: Wikidata, fotos: TVmaze",
        wiki="Wikidata, fotos: Wikimedia",
    ),
    "fr": dict(
        scene="Dans cette scène",
        maybe="{name} ?",
        wrong="Ce n’est pas cette personne",
        none="Aucun d’eux",
        could="Peut-être",
        looking="Recherche des acteurs…",
        nobody="Aucun visage n’est assez visible ici.",
        stranger="Il y a un visage, mais je ne sais pas qui c’est.",
        voices="Ici, les acteurs ne prêtent que leur voix.",
        drawn="Je ne reconnais personne ici.",
        anilist="Personnages : AniList",
        closed="Cette vidéo ne donne pas d’images.",
        unknown="Je ne sais pas qui joue dans ce titre.",
        real="En vrai",
        born="Naissance : {y}",
        bc="{y} av. J.-C.",
        photo="Photo : {by}",
        tmdb="Distribution : TMDB, TVmaze",
        tv="Distribution : TVmaze",
        film="Distribution : Wikidata, photos : TVmaze",
        wiki="Wikidata, photos : Wikimedia",
    ),
    "it": dict(
        scene="In questa scena",
        maybe="{name}?",
        wrong="Non è questa persona",
        none="Nessuno di loro",
        could="Potrebbe essere",
        looking="Cerco chi c’è in scena…",
        nobody="Qui non si vede bene nessun volto.",
        stranger="C’è un volto, ma non so di chi sia. Forse non è nel cast.",
        voices="Qui gli attori prestano solo la voce.",
        drawn="Qui non riconosco nessuno.",
        anilist="Personaggi: AniList",
        closed="Questo video non fornisce immagini.",
        unknown="Non so chi recita in questo titolo.",
        real="Nella realtà",
        born="Nascita: {y}",
        bc="{y} a.C.",
        photo="Foto: {by}",
        tmdb="Cast: TMDB, TVmaze",
        tv="Cast: TVmaze",
        film="Cast: Wikidata, foto: TVmaze",
        wiki="Wikidata, foto: Wikimedia",
    ),
    "pt": dict(
        scene="Nesta cena",
        maybe="{name}?",
        wrong="Não é esta pessoa",
        none="Nenhum deles",
        could="Pode ser",
        looking="À procura dos atores…",
        nobody="Aqui não se vê bem nenhum rosto.",
        stranger="Há um rosto, mas não sei de quem é. Pode não estar no elenco.",
        voices="Aqui os atores só emprestam a voz.",
        drawn="Aqui não reconheço ninguém.",
        anilist="Personagens: AniList",
        closed="Este vídeo não dá imagens.",
        unknown="Não sei quem entra neste título.",
        real="Na vida real",
        born="Nascimento: {y}",
        bc="{y} a.C.",
        photo="Foto: {by}",
        tmdb="Elenco: TMDB, TVmaze",
        tv="Elenco: TVmaze",
        film="Elenco: Wikidata, fotos: TVmaze",
        wiki="Wikidata, fotos: Wikimedia",
    ),
    "hi": dict(
        scene="इस सीन में",
        maybe="{name}?",
        wrong="यह वे नहीं हैं",
        none="इनमें से कोई नहीं",
        could="हो सकता है",
        looking="देख रहे हैं कि कौन है…",
        nobody="यहाँ कोई चेहरा साफ़ नहीं दिख रहा।",
        stranger="एक चेहरा है, पर पता नहीं किसका।",
        voices="यहाँ कलाकारों की सिर्फ़ आवाज़ है।",
        drawn="यहाँ कोई पहचान में नहीं आ रहा।",
        anilist="पात्र: AniList",
        closed="इस वीडियो से तस्वीर नहीं मिल रही।",
        unknown="पता नहीं इसमें कौन-कौन है।",
        real="असली व्यक्ति",
        born="जन्म {y}",
        bc="{y} ईसा पूर्व",
        photo="फ़ोटो: {by}",
        tmdb="कलाकार: TMDB, TVmaze",
        tv="कलाकार: TVmaze",
        film="कलाकार: Wikidata, फ़ोटो: TVmaze",
        wiki="Wikidata, फ़ोटो: Wikimedia",
    ),
}
END = 0.95  # from here on a film may tell how it ended

there = lambda **card: {k: v for k, v in card.items() if v or k in ("name", "picture")}  # only what there is
year = lambda y, words: words["bc"].format(y=-y) if y < 0 else str(y)


def real_one(r, words, over):
    """The card of somebody who lived. How it ended is only told when the film is over."""
    born, died = r.get("born"), (r.get("ending") or {}).get("died") if over else None
    life = (
        f"{year(born, words)} – {year(died, words)}"
        if born and died
        else words["born"].format(y=year(born, words)) if born else ""
    )
    about = over and r["ending"].get("about") or r.get("about") or ""
    return there(
        picture=r.get("photo", ""),
        name=r["name"],
        line=" · ".join(filter(None, (about, life))),
        note=words["photo"].format(by=r["by"]) if r.get("photo") and r.get("by") else "",
        page=r.get("page", ""),
    )


def somebody(p, words, over):
    """Somebody of the cast. In a true story the card opens, with whom they play next to them."""
    card = there(picture=p["photo"], name=p["name"], line=p["role"], ids=p["ids"])
    r = p.get("real")
    return there(
        **card,
        box=p.get("box"),
        buttons=wrong(p, words),
        **(
            dict(
                small=r.get("photo"), open=dict(heading=words["real"], cards=[card, real_one(r, words, over)])
            )
            if r
            else {}
        ),
    )


def character(p, c, words):
    """A character of an anime: its picture and name, who speaks it below and their photo small in the corner. It opens the actor's ordinary card, which every app knows
    what to do with. Somebody nobody speaks is only a picture and a name."""
    spoken = p["name"] != c["name"]
    actor = there(picture=p["photo"], name=p["name"], line=c["name"], ids=p["ids"])
    return there(
        picture=c["picture"],
        name=c["name"],
        line=p["name"] if spoken else "",
        small=p["photo"] if spoken else "",
        ids=p["ids"],
        box=c.get("box"),
        buttons=wrong(c, words),
        open=dict(heading=c["name"], cards=[actor]) if spoken else None,
    )


wrong = lambda p, words: (
    [dict(name=words["none" if len(p.get("options", [])) > 1 else "wrong"], send=dict(report=p["report"]))]
    if p.get("report")
    else []
)
large = lambda p: {**p, "photo": p["photo"].replace("/medium_portrait/", "/original_untouched/")}  # TVmaze's


def doubtful(m, words, over):
    """Somebody it isn't sure about: the face from the picture with a "?" on it, and the likeliest name. It opens the clear face and big photos of whoever it
    could be, because people compare faces and don't know every name."""
    first = m["options"][0]
    return there(
        picture=m["photo"],
        name=words["maybe"].format(name=first["name"]),
        line=first["role"],
        box=m["box"],
        buttons=wrong(m, words),
        open=dict(
            heading=words["could"],
            picture=m["face"],
            cards=[somebody(large(p), words, over) for p in m["options"]],
        ),
    )


def of(said, language, source, nobody_known, coming, over=False):
    """{heading, cards, credit} for an answer of /look. source: tmdb, tv or film, or nothing if nobody but AniList knows the cast. nobody_known: the cast is empty.
    coming: the app will ask again."""
    words = WORDS.get(str(language or "en").lower()[:2], WORDS["en"])
    near = said.get("around", [])
    shown = lambda p: (
        [character(p, c, words) for c in p["characters"]]
        if p.get("characters")
        else [somebody(p, words, over)]
    )
    cards = (
        [card for p in said["people"] if p.get("sure") for card in shown(p)]
        + [doubtful(m, words, over) for m in said.get("maybe", [])]
        + [somebody(p, words, over) for p in near]
    )
    if cards:
        heading = words["scene"]
    elif said.get("anime") and not said.get("empty"):
        heading = words["looking"] if coming else words["drawn"] if "faces" in said else ""
    elif said.get("voices") and not said.get("anime"):
        heading = words["voices"]
    elif nobody_known:
        heading = words["unknown"]
    elif said.get("empty"):
        heading = words["closed"]
    elif coming:
        heading = words["looking"]
    elif "faces" not in said:
        heading = ""  # the video just started
    else:
        heading = words["stranger"] if said["faces"] else words["nobody"]
    true = any("real" in p for p in said["people"] + near)
    drawn = any(p.get("characters") for p in said["people"])
    return dict(
        heading=heading,
        cards=cards,
        credit=(
            " · ".join(
                ([words[source]] if source else []) + [words["anilist"]] * drawn + [words["wiki"]] * true
            )
            if cards
            else ""
        ),
    )

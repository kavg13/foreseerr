"""Anime type labels: demographic, premise, vibe, origin and source, from AniList tags/genres,
MyAnimeList genres/themes/demographics, country of origin and source material.

Each label is (name, category). Categories: demo, premise, vibe, origin, source."""

# alias (lower-case, as AniList or MyAnimeList spells it) -> (label, category)
_ALIASES = {
    # target demographic
    "shounen": ("Shōnen", "demo"), "shoujo": ("Shōjo", "demo"), "seinen": ("Seinen", "demo"),
    "josei": ("Josei", "demo"), "kids": ("Kodomo", "demo"),
    # story premise / setting
    "isekai": ("Isekai", "premise"), "reverse isekai": ("Reverse Isekai", "premise"),
    "mecha": ("Mecha", "premise"), "real robot": ("Mecha", "premise"), "super robot": ("Mecha", "premise"),
    "mahou shoujo": ("Magical Girl", "premise"),
    "idol": ("Idol", "premise"), "idols (female)": ("Idol", "premise"), "idols (male)": ("Idol", "premise"),
    "harem": ("Harem", "premise"), "reverse harem": ("Reverse Harem", "premise"),
    "villainess": ("Villainess", "premise"), "otome game": ("Otome Game", "premise"),
    "reincarnation": ("Reincarnation", "premise"),
    "video games": ("Game World", "premise"), "video game": ("Game World", "premise"),
    "virtual world": ("Game World", "premise"), "vrmmo": ("Game World", "premise"),
    "time loop": ("Time Loop", "premise"), "time manipulation": ("Time Travel", "premise"),
    "time travel": ("Time Travel", "premise"),
    "death game": ("Death Game", "premise"), "survival": ("Survival", "premise"),
    "cultivation": ("Cultivation", "premise"), "martial arts": ("Martial Arts", "premise"),
    "super power": ("Superpowers", "premise"), "superhero": ("Superpowers", "premise"),
    "post-apocalyptic": ("Post-Apocalyptic", "premise"), "cyberpunk": ("Cyberpunk", "premise"),
    "space": ("Space", "premise"), "military": ("Military", "premise"),
    "historical": ("Historical", "premise"), "mythology": ("Mythology", "premise"),
    "vampire": ("Vampire", "premise"), "workplace": ("Workplace", "premise"),
    "food": ("Cooking", "premise"), "cooking": ("Cooking", "premise"), "gourmet": ("Cooking", "premise"),
    "sports": ("Sports", "premise"), "music": ("Music", "premise"), "band": ("Music", "premise"),
    "detective": ("Detective", "premise"), "school": ("School", "premise"),
    # tone / vibe
    "iyashikei": ("Iyashikei", "vibe"),
    "cute girls doing cute things": ("Cute Girls Doing Cute Things", "vibe"), "cgdct": ("Cute Girls Doing Cute Things", "vibe"),
    "slice of life": ("Slice of Life", "vibe"),
    "chuunibyou": ("Chūnibyō", "vibe"),
    "yuri": ("Yuri / GL", "vibe"), "girls love": ("Yuri / GL", "vibe"),
    "boys' love": ("BL", "vibe"), "boys love": ("BL", "vibe"), "yaoi": ("BL", "vibe"),
    "ecchi": ("Ecchi", "vibe"), "psychological": ("Psychological", "vibe"), "horror": ("Horror", "vibe"),
    "gore": ("Gore", "vibe"), "tragedy": ("Tragedy", "vibe"),
}

_COUNTRY = {"CN": ("Donghua", "origin"), "KR": ("Aeni (Korean)", "origin"), "TW": ("Taiwanese", "origin")}

_SOURCE = {
    "LIGHT_NOVEL": "Light novel", "WEB_NOVEL": "Web novel", "MANGA": "Manga", "ORIGINAL": "Original",
    "VIDEO_GAME": "Game", "GAME": "Game", "VISUAL_NOVEL": "Visual novel", "NOVEL": "Novel",
    "WEB_MANGA": "Webtoon / web manga", "COMIC": "Comic", "4_KOMA_MANGA": "Manga",
}

ORDER = {"demo": 0, "premise": 1, "vibe": 2, "origin": 3, "source": 4}
MIN_TAG_RANK = 60  # AniList tag relevance (0-100)


def derive(names=(), country=None, source=None):
    """names: AniList genres + relevant tag names, or MyAnimeList genres/themes/demographics."""
    out = {}
    for n in names:
        hit = _ALIASES.get((n or "").strip().lower())
        if hit:
            out[hit[0]] = hit[1]
    if country in _COUNTRY:
        out[_COUNTRY[country][0]] = "origin"
    if source and source.upper() in _SOURCE:
        out[_SOURCE[source.upper()]] = "source"
    # "Isekai" + "Reverse Isekai" both present -> keep the specific one
    if "Reverse Isekai" in out:
        out.pop("Isekai", None)
    return [{"t": t, "c": c} for t, c in sorted(out.items(), key=lambda x: (ORDER[x[1]], x[0]))]


def from_anilist(media):
    names = list(media.get("genres") or [])
    for t in media.get("tags") or []:
        if not t.get("isMediaSpoiler") and (t.get("rank") or 0) >= MIN_TAG_RANK:
            names.append(t["name"])
    return derive(names, media.get("countryOfOrigin"), media.get("source"))


DESCRIPTIONS = {
    # audience
    "Shōnen": "Made for teen boys. Usually action, rivalry, friendship and tournaments, though plenty of romances count too (Naruto, Demon Slayer).",
    "Shōjo": "Made for teen girls. Focuses on romance, relationships, emotional drama and growth (Fruits Basket, Sailor Moon).",
    "Seinen": "Made for adult men. Anything from gritty action and psychological thrillers to grounded workplace comedies (Berserk, Monster).",
    "Josei": "Made for adult women. Realistic romance, careers and adult relationships (Nana, Wotakoi).",
    "Kodomo": "Made for young children (Pokémon, Doraemon).",
    # premise
    "Isekai": "\"Another world\": the hero is transported to, reborn in or trapped in a fantasy or parallel world (Re:Zero, Slime).",
    "Reverse Isekai": "Fantasy characters or historical figures end up in the modern real world (The Devil is a Part-Timer!).",
    "Mecha": "Giant piloted robots, from gritty war dramas to over-the-top super-robot action (Gundam, Gurren Lagann).",
    "Magical Girl": "Mahō shōjo: young characters gain magical powers and transformation outfits to fight evil (Cardcaptor Sakura, Madoka Magica).",
    "Idol": "Aspiring or active pop stars: music, rehearsals and industry competition (Love Live!, Oshi no Ko).",
    "Harem": "One main character surrounded by several love interests (The Quintessential Quintuplets).",
    "Reverse Harem": "A heroine surrounded by several male love interests (Ouran High School Host Club).",
    "Villainess": "The heroine wakes up as the villainess of a story or otome game and tries to avoid her doomed ending (My Next Life as a Villainess).",
    "Otome Game": "Set in, or inside the world of, a dating game aimed at women.",
    "Reincarnation": "The main character dies and is reborn, often keeping memories of their past life (Mushoku Tensei).",
    "Game World": "Takes place in a video game or virtual world, such as a VRMMO, or runs on game rules like levels and stats (Sword Art Online, Shangri-La Frontier).",
    "Time Loop": "Characters relive the same stretch of time over and over (Re:Zero, Steins;Gate).",
    "Time Travel": "Characters travel through or manipulate time (Tokyo Revengers).",
    "Death Game": "Characters are forced into a deadly game where losing means dying (Future Diary, Btooom!).",
    "Survival": "Characters struggle to stay alive against hostile surroundings or each other.",
    "Cultivation": "Xianxia/wuxia staple: training body and spirit to climb power realms and become immortal. Common in Chinese donghua.",
    "Martial Arts": "Hand-to-hand fighting styles and training are central.",
    "Superpowers": "Characters have super abilities or quirks (My Hero Academia).",
    "Post-Apocalyptic": "Set after the collapse of civilization.",
    "Cyberpunk": "High-tech, low-life futures: megacorps, cybernetics and neon cities (Cyberpunk: Edgerunners).",
    "Space": "Set in outer space: starships, planets, space travel.",
    "Military": "Armies, soldiers and warfare are central.",
    "Historical": "Set in a real historical period.",
    "Mythology": "Draws on gods, myths and folklore.",
    "Vampire": "Vampires feature prominently.",
    "Workplace": "Centres on jobs, coworkers and office or shop life.",
    "Cooking": "Food, cooking and eating are central (Food Wars!, Campfire Cooking).",
    "Sports": "Centres on a sport and its competitions (Haikyu!!, Blue Lock).",
    "Music": "Bands, performers or music-making are central (Bocchi the Rock!, Your Lie in April).",
    "Detective": "Solving crimes and mysteries (Detective Conan).",
    "School": "Mostly set at school, with classes, clubs and student life.",
    # vibe
    "Iyashikei": "\"Healing\" anime: peaceful, low-conflict and meant to relax you (Laid-Back Camp, Mushishi).",
    "Cute Girls Doing Cute Things": "Low-stakes slice of life about cute characters' everyday hobbies and school days (K-On!).",
    "Slice of Life": "Everyday life with little or no overarching plot (nichijōkei).",
    "Chūnibyō": "\"Eighth-grader syndrome\": teens who act out grand delusions of having secret powers (Love, Chunibyo & Other Delusions).",
    "Yuri / GL": "Girls' Love: romance or close emotional relationships between women (Bloom Into You).",
    "BL": "Boys' Love: romance between men (Given).",
    "Ecchi": "Lots of fan service and sexual humour, short of explicit content.",
    "Psychological": "Plays with characters' minds and morality; tense and cerebral (Death Note).",
    "Horror": "Meant to scare or disturb.",
    "Gore": "Graphic, bloody violence.",
    "Tragedy": "Built around loss and sorrow; expect heavy endings.",
    # origin
    "Donghua": "Chinese animation, often fantasy and cultivation stories (Link Click, Heaven Official's Blessing).",
    "Aeni (Korean)": "Korean animation, often adapted from webtoons.",
    "Taiwanese": "Animation from Taiwan.",
    # source
    "Light novel": "Adapted from a light novel: illustrated Japanese novels for young adults.",
    "Web novel": "Adapted from a novel first published online (many isekai start this way).",
    "Manga": "Adapted from a manga (Japanese comic).",
    "Original": "An original story, not based on existing books or comics.",
    "Game": "Adapted from a video game.",
    "Visual novel": "Adapted from a visual novel (story-driven game).",
    "Novel": "Adapted from a prose novel.",
    "Webtoon / web manga": "Adapted from a comic first published online, like a webtoon.",
    "Comic": "Adapted from a comic.",
}


def describe(label):
    return DESCRIPTIONS.get(label, "")

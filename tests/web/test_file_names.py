"""Name of the downloaded .md. The zip uses the server's version of the slug
(``slugify_file_name``), so both implementations must agree."""

from app.services.transcription.export import transcription_slug
from tests.web.support import ended

EXPECTED = {
    "Áudio: Exemplo — Parte 1.m4a": "audio-exemplo-parte-1",
    'Tom & Jerry "ao vivo" d\'água.MP3': "tom-jerry-ao-vivo-d-agua",
    "  --já__limpo--  ": "ja-limpo",
    "sem.extensao.conhecida.txt": "sem-extensao-conhecida-txt",
    "???.mp4": "transcription_a4",  # nothing left: falls back to the id
}
TRICKY = [
    *EXPECTED,
    "duas.mp3.md",
    "a\u0301e\u0302 decomposto.webm",
    "ﬁne ½ ² Ⅷ ①",  # compatibility characters
    "İstanbul IŞIK ß ẞ",  # lowercase that changes the length
    "日本語のタイトル.m4a",
    "한국어 제목",
    "Привет, мир!",
    "ΌΣΟΣ ΣΑΣ",  # final sigma
    "हिन्दी शीर्षक",  # marks outside the Latin range
    "emoji 🎧 no meio 👩‍👩‍👧",
    "nova\nlinha.mp3\n",
    "tab\te\u00a0espaço\u200bzero",
    "x" * 300,
    ".mp3",
]


def test_downloaded_file_names(web):
    names = {f"a{i}": name for i, name in enumerate(TRICKY)}
    web.api.audios = [ended(i, "título", name=name) for i, name in names.items()]
    web.api.texts = {("audio", i): "texto" for i in names}
    web.open("transcription")
    for count, media_id in enumerate(names, start=1):
        web.action("download", media_id).click()
        files = web.downloads(count)

    saved = [file["name"].removesuffix(".md") for file in files]
    assert saved[: len(EXPECTED)] == list(EXPECTED.values())
    assert saved == [transcription_slug(name, i) for i, name in names.items()]

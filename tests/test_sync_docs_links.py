"""A link to the Word file moves to its PDF once there is one."""

from jobhunter import links as liens
from jobhunter.programs import sync_docs
from jobhunter.storage import queue as queue_io


def test_le_lien_word_passe_au_pdf(file_temporaire, tmp_path, monkeypatch):
    monkeypatch.setattr(sync_docs, "QUEUE", queue_io.CHEMIN)
    avec, sans = tmp_path / "avec.docx", tmp_path / "sans.docx"
    for f in (avec, sans, avec.with_suffix(".pdf")):
        f.write_bytes(b"x")
    with queue_io.transaction() as q:
        for f in (avec, sans):
            q.append(
                {"entreprise": f.stem, "poste": "P", "url": "u" + f.stem, "cv": liens.url_de(f)}
            )
    assert sync_docs.pass_links(dry=True) == (1, 0)
    assert sync_docs.pass_links() == (1, 0)
    assert [o["cv"] for o in queue_io.charger()] == [
        liens.url_de(avec.with_suffix(".pdf")),
        liens.url_de(sans),
    ]

"""WTJ is searched with the profile's words; the banks' pages only for finance."""


def test_wtj_suit_le_profil(monkeypatch):
    from jobhunter.programs import scrape_jobs
    from jobhunter.sources import cli as sources_cli
    from jobhunter.sources import keywords

    monkeypatch.setattr(
        keywords, "mots", lambda _s, _d, n: ["animatrice", "animateur jeunesse"][:n]
    )
    urls = scrape_jobs.wtj_recherches()
    assert urls[0].endswith("q=animatrice&sort=mostRecent")
    assert not any("esg" in u for u in urls)
    # A followed company: that one only. A bare WTJ entry: the banks for finance only.
    assert scrape_jobs.wtj_entreprises("https://www.welcometothejungle.com/fr/companies/ucpa") == [
        "ucpa"
    ]
    monkeypatch.setattr(sources_cli, "_vise_finance", lambda: False)
    assert scrape_jobs.wtj_entreprises("https://www.welcometothejungle.com/fr") == []
    monkeypatch.setattr(sources_cli, "_vise_finance", lambda: True)
    assert "amundi" in scrape_jobs.wtj_entreprises("https://www.welcometothejungle.com/fr")

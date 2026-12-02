# O.C.D.26 — Command Deck / sjednocená revize

## Co obsahuje
- Novou hlavní stránku jako barevný navigační palubní panel, šest klikacích monitorů.
- Přístup k původním detailům: živá měření, světový radar, prognózy, výzkum a příběh projektu.
- Češtinu a angličtinu, responzivní rozložení.
- Napojení čísel z existujících měřicích modulů do hlavních karet, pokud jsou dostupná.
- Zachované původní datové skripty a zdroje. Není přidáno žádné falešné měření.

## Důležité omezení
Statické GitHub Pages nedokážou samy provozovat lokální IMAP synchronizaci nebo serverové API.
Karty bez dat zobrazují neutrální text; stav „neobvyklé“ zatím nevyhodnocujeme bez historické základny.

## Nasazení
1. Rozbal složku OCD26_AUTO_PUBLISH_FINAL na Plochu.
2. Spusť NASTAVIT_JEDNOU.command (vyžaduje GitHub CLI a přihlášení).
3. Před potvrzením veřejného repozitáře zkontroluj, že zveřejňuješ jen tento balíček.
4. GitHub Pages v repozitáři: Settings > Pages > Source: GitHub Actions.
5. Další změny publikuj přes AKTUALIZOVAT.command, který nevrací staré lokální verze.

Změny webu se publikují po git push. Samovolné generování nového kódu bez schválení tento balíček neprovádí.

## World Radar

Python 3.10+ runs the data collector recovered from the V022 archive in
`moon88/server.py`. Run `python3 moon88/publish_radar.py site` to build the
CZ/EN feeds and diagnostics from public sources. GitHub Pages serves the
resulting JSON files under each language's `data/` directory. The current
USGS, NOAA and NASA browser adapters continue to serve the observatory.

The **Test World Radar** workflow on `repair/data-infrastructure` runs the
collector and uploads the complete site as a preview artifact. Unzip it and
serve it with `python3 -m http.server --directory <preview-directory>`.
Check both language pages and their `data/world-radar-status.json` files.

After the preview is verified and the branch is approved for release, set the
repository Actions variable `OCD26_RADAR_PUBLISH` to `true` for the release to
`main`. Scheduled runs build both feeds and publish to `gh-pages` hourly.
When either feed has no usable reports, the run fails before updating the
published site. A report's original publication date and each snapshot's
collection time remain visible. RSS grouping and automated Czech translation
are best effort. The archived Protext database, mailbox sync and its state
are outside this public publishing path.

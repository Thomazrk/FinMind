# Research-terminal

Lokal markedsterminal med kommandolinje og fire paneler. Gratis kilder, ingen API-nøgler, ingen installation ud over Python 3.10+.

    cd terminal
    python3 server.py        # åbn http://127.0.0.1:8765

På Windows: kør også `pip install tzdata` én gang.

Skriv `KBH GP`, `NOVO-B.CO FA`, `WEI` eller et selskabsnavn. `HELP` viser alle funktioner.

| Område | Koder |
|---|---|
| Marked | MON WEI CMD FX GC ECO IMAP TOP EVTS EQS |
| Selskab | GP DES FA EE CN FIL HDS SI OMON COMP HP |
| Research | TEST PORT FNG AUD |

## Dine egne data
`data/` er udeladt af git. Læg testloggen i `data/tests.json`. Overvågningsliste og grupper står i `config.json`.
`python3 research.py collect` (ca. 2-4 min) bygger grundlaget for `AUD`.
Tilføj `SPSM` (SmallCap 600) eller `SPY` (S&P 500) for at køre samme regel på et andet univers.

## Grænser
- Yahoo er uofficiel, kan være forsinket og kan ændre sig uden varsel. Egnet til research, ikke til handel.
- SEC beder automatiske klienter om kontaktinfo. Sæt selv miljøvariablen `SEC_USER_AGENT`, hvis du vil oplyse den.
- `FNG` finder guidance på ordvalg via SEC's fuldtekstsøgning og læser ikke tallene. Tærsklen på 5 % skal du selv kontrollere.
- `python3 momentum.py` regner momentum i Europa og USA på Kenneth Frenchs porteføljer, hvor afnoterede aktier er med.
- `python3 paper_d.py log.json` kører Test D, en automatisk paper-handel. Den kan ikke sende ordrer og bogfører aldrig samme måned to gange.
- Consensus i `EE`, `FNG` og `AUD` er set bagud og erstatter aldrig snapshots fra før publicering.
- Terminalen kan ikke sende ordrer og lytter kun på din egen maskine.

Test: `python3 -m unittest test_terminal`. Grafer: TradingView Lightweight Charts (Apache-2.0, `static/vendor`).

## Test E: Claude som analytiker

`analyst.py` finder nye regnskaber fra MidCap 400 på PR Newswire, lægger en sagsmappe til hvert og bogfører Claudes
beslutning før indgangskursen. Fiktive penge; programmet kan ikke sende ordrer. Reglen står øverst i filen og er frosset
26-12-2026. Loggen ligger ikke i dette offentlige repo.

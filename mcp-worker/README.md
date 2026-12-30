# mcp-worker: Reconstructor runner

Processes the queued Reconstructor requests through Phrasly, then stops. Everything it needs is in this
folder; it doesn't use `app_server/` or `experiment/`, so you can copy the folder anywhere and run it.

## Files

| File | What it is |
|---|---|
| `taskrunner.py` | **The main worker.** Runs until stopped: takes requests one at a time, sends them to the Deceptioner, saves the output. |
| `reconstructor-runner.py` | Older one-shot runner that uses Phrasly instead, then exits. |
| `reconstructor_db.py` | Azure SQL access (requests and the engine count). |
| `phrasly_oauth.py` | Phrasly sign-in (OAuth, tokens kept in `~/.phrasly_mcp/`). |
| `deceptioner.py` | Deceptioner client (standard library only). Not used by the runner yet. |
| `requirements.txt` | Python packages. |
| `.env.example` | Settings template. Copy to `.env`. |

## Setup (once)

Needs Python 3.10 or newer.

```
cd mcp-worker
python -m venv .venv
.venv\Scripts\activate          (Windows)      source .venv/bin/activate   (macOS/Linux)
pip install -r requirements.txt
copy .env.example .env          (Windows)      cp .env.example .env        (macOS/Linux)
```

Then fill in the four `AZURE_SQL_*` values in `.env`. This computer's IP address must be allowed in the
Azure SQL server's firewall (Azure portal: SQL server > Networking > Add your client IPv4 address).

## Run the task runner

```
python taskrunner.py
```

It counts itself in as one connected engine (the website shows "Engines connected"), then repeats:
take the oldest request that is queued, or failed / processing with no update for 60 seconds; mark it
processing; send its text to the Deceptioner; save the output as completed, or mark it failed. A request
is tried at most 3 times (`MAX_ATTEMPTS` in `taskrunner.py`); after that it stays failed. It sends at
most 5 requests per minute (`MAX_PER_MINUTE`). When nothing is due it checks every 10 seconds. Stop it with Ctrl+C; it then counts itself out again.
You can run several at once (on one or more computers); they never take the same request.

If it is killed so hard that it can't disconnect, reset the engine count on the website's System page.

## Run the Phrasly runner (one-shot)

```
python reconstructor-runner.py
```

The first run opens a browser to sign in to Phrasly.

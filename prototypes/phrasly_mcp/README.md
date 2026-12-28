# Phrasly MCP client (prototype)

A small command-line program that connects to Phrasly's MCP server, lists its tools and calls them.
It is a standalone experiment: it is not part of the Essay Doctor app and is not deployed.

## Setup

```
pip install -r requirements.txt
```

Get a Phrasly API key from the Phrasly Business dashboard, then create `.env` in this folder:

```
PHRASLY_API_KEY=your-key-here
```

`.env` is gitignored, so the key stays on your machine.

## Use

```
python client.py tools
python client.py call <tool-name> --arg text=@draft.txt
python client.py call <tool-name> --json "{\"text\": \"Some text to check\"}"
```

Run `tools` first: it prints each tool's name and the arguments it takes.

## How it connects

- Server: `https://business.phrasly.ai/mcp` (override with `--url` or `PHRASLY_MCP_URL`).
- Transport: MCP Streamable HTTP, using the official `mcp` Python SDK.
- Auth: the API key is sent in the `x-api-key` header. The server also supports OAuth sign-in,
  which this prototype does not implement. The consumer server at `https://phrasly.ai/api/mcp`
  only accepts OAuth, so it won't work with this client as written.

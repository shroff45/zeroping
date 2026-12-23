# LedgeAI

**Fully offline, on-device AI cashflow copilot for Indian SMEs.**

Four deterministic financial engines find the problems. A local Gemma 4 model
explains them in plain English and drafts the collection email and WhatsApp
follow-up. Nothing ever leaves the laptop.

**Tagline:** *The math finds the problem. Gemma explains it. You fix it. All on your device.*

## Quick start

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows (git-bash: source .venv/Scripts/activate)
pip install -r requirements.txt

# Seed the demo database (run once)
python data/seed.py
cp data/ledgeai.db data/golden.db

# Run the app
streamlit run app.py
```

### Using your own data

The app opens with a sample business whose dates are fixed at 18 July 2026. Choose
**Use my own data** to enter your business name, bank balance and regular monthly
costs. This removes the sample data from your local ledger, and from then on every
calculation uses today's date.

Current limits: invoices and bank statements can be imported, but the app has no
screen yet for one-off bills, past payment records or marking an invoice as paid.

To prepare the AI text in advance, start Ollama and run `python warm_cache.py`.

## Architecture

See `ARCHITECTURE.md` and the master plan in `docs/`.

## The one rule

The LLM narrates numbers the engines computed. It never computes, estimates,
or invents. Enforced by a mechanism (grounding firewall), not a promise.

## License

Hackathon project — TBD.

# LedgeAI

**Fully offline, on-device AI cashflow copilot for Indian SMEs.**

Four deterministic financial engines find the problems. A local Gemma 4 model
explains them in plain English. The Recovery page then works a late invoice from
the first reminder to a claim file. The app sends nothing by itself: a message
leaves only when the owner opens it in their own email or WhatsApp.

**Tagline:** *The math finds the problem. Gemma explains it. You fix it. All on your device.*

## Quick start

Needs Python 3.12 or 3.13.

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows (git-bash: source .venv/Scripts/activate)
pip install -r requirements.txt

# Run the app
streamlit run app.py
```

### Using your own data

The app opens with a sample business whose dates are fixed at 18 July 2026. Choose
**Use my own data** to enter your business name, bank balance and regular monthly
costs. This removes the sample data from your local ledger, and from then on every
calculation uses today's date.

Keep it up to date in the **Invoices** and **Bills** pages: add bills, mark bills
and invoices as paid, and record past payments. Late-payer detection needs 3 past
payments from a customer. The invoice CSV can include a `paid_date` column, and
importing the same file again does not add its invoices twice.

To prepare the AI text in advance, start Ollama and run `python warm_cache.py`.

## Recovering a late invoice

`agent/recovery_agent.py` decides the next step and stops when it needs the owner:

1. **Documents** (`data/documents.py`, `engine/document_check.py`): reads the invoice,
   purchase order, delivery proof and messages, and lists what is missing or does not agree.
   Scans and photos are read on this computer (`data/ocr.py`). Unclear values are left blank;
   the owner must check the rest. Handwriting and Hindi scans are not read reliably.
   Known customers are recognised by name, and a total is taken from the tax table only if it adds up.
2. **MSMED Act check and interest** (`engine/msmed.py`): uses the dated rules in
   `data/legal_rules.json`.
3. **Reminders** (`llm/reminders.py`): polite, firm, then final, in English or Hindi.
   The owner approves the wording.
4. **Claim file** (`engine/claim_file.py`): a ZIP for a CA or lawyer to review.

**Ask the AI what to do next** (`agent/planner.py`): the local model reads the customer's reply and the
rest of the case, then picks one step. It can only pick steps the fixed rules allow, and it cannot send,
file or save anything. In 16 made-up cases written before the run, it chose well in 16 and the fixed
rules alone in 8. The cases are simple, so expect mistakes on real ones.

**Checked:** the RBI Bank Rates on rbi.org.in, and sections 2(b) and 15 to 18 in the 2006 text on
India Code. **Not confirmed yet:** the wording of the 2026 amendment, which suppliers are covered, and
the Hindi text, which no Hindi speaker has reviewed. This is not legal advice.

## Guided demo

To test every button yourself, follow [TESTING.md](TESTING.md).

Click **▶️ 3-minute demo** on the start page (or under Settings): one made-up late invoice, from first warning to claim file, in
five steps. It uses the real rules and checks on a copy in memory, so it never opens your ledger and
sends nothing. The AI step runs live and shows a saved answer, labelled as saved, if the model is off or
takes more than 25 seconds. The script is in `DEMO.md`.

## Tests

`pip install pytest`, then `python -m pytest`.

## The one rule

The LLM narrates numbers the engines computed. It never computes, estimates,
or invents. Enforced by a mechanism (grounding firewall), not a promise.

## License

Hackathon project — TBD.

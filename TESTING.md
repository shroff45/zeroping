# Test LedgeAI yourself, step by step

Allow about 45 minutes. Do the parts in order, because the expected numbers depend on the steps before.
Tick each box if you see what it says. If not, write down the step number and take a screenshot.

The files to upload are in the `test_files` folder. They are made up and safe to share.

## Part 0. Get ready

```powershell
cd $HOME\zeroping
git pull
uv venv --python 3.13                      # first time only
uv pip install -r requirements.txt         # first time only
uv run streamlit run app.py
```

For the live AI (Parts 7 and 8), install [Ollama](https://ollama.com/download), open it, then run this in a
second window. It downloads about 6 GB:

```powershell
ollama pull gemma4:e4b-it-qat
```

**This test uses the sample business.** If you already entered your own data, stop: step 1.2 deletes it.

## Part 1. Start page

- [ ] **1.1** The page is cream and green with a plant picture. It says the AI is ready (green dot) or off (white dot).
- [ ] **1.2** Open **Reload the sample business**, click **Reset demo data**. No error appears.
- [ ] **1.3** Click **Analyse**. The dashboard opens within a few seconds.

## Part 2. Dashboard and menus

- [ ] **2.1** It says **12 days**, and **45 days if Apex Builders pays ₹1,85,000**.
- [ ] **2.2** The cards say: cash ₹1,17,000, late payments ₹2,33,000, bills ₹2,28,000, buffer ₹50,000.
- [ ] **2.3** Click **1W**: "Runs out 31 Jul" disappears. Click **2W**, **1M**, **2M**, **3M**: it is back.
- [ ] **2.4** The calendar circles 18 and has dots on 20, 28 and 31.
- [ ] **2.5** Click all seven buttons in the left menu. Each opens its page and is highlighted.
- [ ] **2.6** Click all six numbered tabs on the right. They open the same pages.
- [ ] **2.7** On the dashboard, click each of these, then come back:

| Button | Opens |
|---|---|
| Round menu button, top right | Settings |
| Read and approve | Recovery |
| See all | Bills |
| Add invoice | Invoices |
| Add bill | Bills |
| Read reminder, Claim file | Recovery |

## Part 3. Bills

- [ ] **3.1** The page says safe to spend ₹67,000, pay now ₹45,000, waiting ₹1,48,000, more time ₹35,000.
- [ ] **3.2** Open **Add a bill**. Click **Add bill** with the boxes empty. It asks you to fill them in.
- [ ] **3.3** Enter `Power Company` and `9000`, then click **Add bill**. It says the bill was added. The dashboard shows ₹2,37,000 and 5 bills.
- [ ] **3.4** Open **Mark a bill as paid**, choose Power Company and **It was added by mistake**, then click **Delete bill**. It says deleted.
- [ ] **3.5** Choose Prestige Properties and **I paid it**, then click **Mark as paid**. On the dashboard, cash is ₹72,000 and lasts **4 days**.
- [ ] **3.6** Open **How this plan was built** and **Your cash after each payment**. Both show text.

## Part 4. Invoices

- [ ] **4.1** Open **Add an invoice** and upload `1_invoice.pdf`. It reads Lotus Interiors, 70800, 20 May 2026, 30 days.
- [ ] **4.2** Click **Add this invoice**. It says 1 added.
- [ ] **4.3** Remove the file, then upload `2_invoice_photo.jpg`. It warns that this is a photo and reads the same values. The first photo can take a while.
- [ ] **4.4** Click **Add this invoice**. It says 0 added, 1 skipped, because it is the same invoice.
- [ ] **4.5** Open the **Many at once (CSV)** tab, upload `3_invoices.csv` and click **Import 5 invoices**. It says 5 added. North Star Traders is now unusually late.
- [ ] **4.6** Open the **Past payment** tab. Enter customer `Old Client` and amount `5000`, then click **Save past payment**. It says 1 added.
- [ ] **4.7** Open **Mark an invoice as paid**, choose Metro Interiors and click **Mark as paid**. On the dashboard, cash is ₹1,20,000.

## Part 5. Data

- [ ] **5.1** Upload `3_invoices.csv` under **List of invoices (CSV)** and click **Add these invoices**. It says 0 added, 5 skipped.
- [ ] **5.2** Upload `4_bank_statement.pdf` and click **Update Ledger**. It says 6 months updated. Cash is now ₹1,30,000.
- [ ] **5.3** Open **Business details**, change the safety buffer to `20000` and click **Save details**. The dashboard shows ₹20,000.
- [ ] **5.4** Go to **Settings**, open **Reload the sample business** and click **Reset demo data**. Click **Analyse**. The dashboard is back to 12 days and ₹1,17,000.

## Part 6. Recovery and forecast

- [ ] **6.1** Open **Recovery**. It suggests starting with Apex Builders.
- [ ] **6.2** Under **Documents**, upload `5_apex_invoice.pdf` and click **Add to this case**. Do the same with files 6, 7 and 8. The heading then says **Documents (4)**.
- [ ] **6.3** Click **Remove** beside the purchase order. The page says it is missing. Click **Add sample purchase order** to put it back.
- [ ] **6.4** Open **Questions only you can answer**. Keep the date, choose **Yes** for the payment period and **No** for objections, then click **Save answers**. An interest estimate appears.
- [ ] **6.5** Switch the reminder to **Hindi**, then back to **English**.
- [ ] **6.6** Add a few words to the WhatsApp message. Without approving, open **Bills**, then come back. Your words are still there.
- [ ] **6.7** Click **Approve wording**. The send buttons appear with your words.
- [ ] **6.8** Click **Open in WhatsApp** and **Open in Email App**. Each opens with your text. Close them without sending.
- [ ] **6.9** Click **I sent this** under WhatsApp. The dashboard says you reminded Apex Builders.
- [ ] **6.10** On Recovery, open **The customer replied**, type `We will pay next Friday` and click **Save reply**. It appears under **What happened so far**.
- [ ] **6.11** Tick **Prepare the claim without waiting for all the reminders**, then click **Approve and prepare the claim file**.
- [ ] **6.12** Click **Download claim file**. The ZIP has 7 files. Open `00_Claim_Summary.pdf` and check the names and amounts.
- [ ] **6.13** Open **Forecast** and click **Show me**. It says ₹1,85,000, not in 90 days, and Low risk.

## Part 7. Settings and AI

- [ ] **7.1** Open each box: how the numbers were checked, the risk score, GST dates and the loan check. The risk is Critical, 32/100.
- [ ] **7.2** Click **Write summary with AI**. The summary changes. If the AI was too slow, a message says so.
- [ ] **7.3** Ask Gemma each question. The words will differ, but the amounts must match the app:

| Ask | The answer should mention |
|---|---|
| Whom should I chase? | Apex Builders, ₹1,85,000 |
| What happens if Apex pays? | Risk goes from critical to low |
| Is Metro late? | ₹48,000, 2 days overdue |
| मेरा पैसा कब तक चलेगा? | Cash runs out on day 13 |

- [ ] **7.4** On Recovery, click **Ask the AI what to do next**. It suggests one step and gives a reason.
- [ ] **7.5** Click **Write it with AI** if a new reminder is offered. Check every amount. After step 6.9 there may be none, so test this on another late invoice, such as Metro Interiors.
- [ ] **7.6** Optional, and only with 16 GB of memory or more: run `ollama pull gemma4:12b-it-qat` (7.2 GB) and reload the page. Choose it under **AI model**, then repeat 7.2. It can take a minute or more. Close and reopen the app: your choice is remembered.
- [ ] **7.7** Close Ollama and reload the page. The dot is white, and every page still works.

## Part 8. The 3-minute demo

- [ ] **8.1** Open Ollama again. In **Settings**, click **3-minute demo**, then **Get the AI ready**.
- [ ] **8.2** Click **Next**. Switch the language, then click **Approve wording**. Click **Change it**, then approve again.
- [ ] **8.3** Click **Next**, then **Ask the AI what to do next**. It suggests checking your bank.
- [ ] **8.4** Type your own reply, such as `The goods were damaged`, and ask again.
- [ ] **8.5** Click **Next**, then **Add the missing purchase order**.
- [ ] **8.6** Click **Next**, then **Approve and prepare the claim file**, then download it.
- [ ] **8.7** Click **Back**, **Start again**, then **Leave demo**.

## Part 9. A business of your own

- [ ] **9.1** On **Data**, open **Use my own data**. Enter a name and your cash. Double-click the amount cells and enter the rent and salaries. Click **Start my ledger**, then **Analyse**.
- [ ] **9.2** The dashboard shows your business name and today's date. Apex Builders is gone.
- [ ] **9.3** Under **Monthly costs** on the Data page, change an amount and click **Save costs**, then **Analyse**.
- [ ] **9.4** Close the app and start it again. Your business is still there.
- [ ] **9.5** In **Settings**, open **Reload the sample business**. The reset button works only after you tick the box.

## Part 10. Last checks

- [ ] **10.1** Turn off Wi-Fi and repeat steps 1.3 and 7.2. Everything still works.
- [ ] **10.2** Make the browser window narrow. The sections stack and nothing is cut off.

## Still to check with other people

These cannot be tested by clicking:

- A CA or lawyer: the claim file, the 45-day rule and the interest.
- A Hindi speaker: the Hindi reminders.
- A business owner: their own invoices and a real bank statement.

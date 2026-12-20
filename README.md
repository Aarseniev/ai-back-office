# AI back office

It reads invoices, receipts, bank statements and CVs, and turns them into rows for Google Sheets, Excel and QuickBooks. When a value is in doubt, it is marked yellow and a person decides.

**[See the case page and check an invoice yourself](https://aarseniev.github.io/ai-back-office/)** or **[open the live demo office](https://larkmoor-demo.denmarkeast.cloudapp.azure.com/back-office/?demo)**

![A receipt is read, a wrong total is marked yellow, a person corrects it, and the owner sees the costs](site/assets/demo.gif)

This is a demo for a fictional company, Cobblewick Interiors. Every company, person and document in it is made up.

## What it does

- **Collects documents** from a mailbox (PDF, JPG, PNG and Word attachments), a Google Drive folder and an upload page.
- **Reads them with Claude:** first the type, then the fields of that type, with every line and transaction.
- **Checks them with normal code:** sums, balances, dates, and if the value is really in the text of the PDF. Photos and scans are read twice and compared.
- **Finds duplicates:** the same file, and the same invoice as another file or photo.
- **Asks a person when in doubt.** The doubtful values are yellow, with the reason and the place in the document. Documents without any doubt are approved automatically. Set `REVIEW_ALL=1` if a person should look at everything.
- **Learns the category:** when a person changes the category of a supplier, the next document of this supplier gets it too.
- **Sends results** to Google Sheets, Excel, CSV and CSV files for QuickBooks Online. A dashboard shows costs by month and category. Telegram sends an alert when a document waits or a connection fails.

## How it works

```mermaid
flowchart LR
  M[Mailbox] --> Q[(Queue in Postgres)]
  D[Google Drive folder] --> Q
  U[Upload page] --> Q
  Q --> C["Claude<br/>type, then fields"]
  C --> K["Checks in code<br/>sums, dates, text, duplicates"]
  K -->|no doubt| A[Approved]
  K -->|in doubt| P[A person looks at the yellow values]
  K -.->|alert| T[Telegram]
  P --> A
  A --> S[Google Sheets]
  A --> X[Excel, CSV, QuickBooks files]
  A --> B[Dashboard]
```

| Document | Fields | Goes to |
|---|---|---|
| Invoice | supplier, tax ID, number, dates, order number, lines, discount, shipping, tax, total, category | tab `Invoices`, bills file for QuickBooks |
| Receipt | shop, date, items, tip, tax, total, category | tab `Receipts` |
| Bank statement | bank, period, opening and closing balance, every transaction with a category | tab `Bank`, bank file for QuickBooks |
| CV | contact, title, skills, languages, education, jobs with dates | tab `Candidates` |

The fields are in [`office/templates.py`](office/templates.py), the categories and their QuickBooks accounts in [`office/categories.json`](office/categories.json).

**When something goes wrong.** If Claude or Google does not answer, the document waits and is tried again after 1, 5, 15, 60 and 180 minutes. After that it stays visible as failed, with the reason. A broken or wrong file is never dropped silently.

## How your data is protected

- **Roles:** people who see finance do not see CVs, and the other way round. The server checks this for every page, file and export.
- **The mailbox is only read.** Nothing is deleted, moved or marked as read. The Google Drive folder needs only the viewer right.
- **Text in a document is never an order.** Claude has no tools here. It can only fill in the form, and the checks run after it.
- **Old CVs are deleted** after 180 days. You can change this.
- **A daily limit for AI costs.** When it is reached, documents wait until the next day.
- **Passwords** are stored only as hashes, with a break after five wrong ones. Excel and CSV files can't start formulas from a document.

Documents are sent to the Claude API to be read. Check its data terms, and tell candidates, before you use it for CVs.

## Results

| | |
|---|---|
| Values read correctly | 1,858 of 1,894 (98.1%) |
| Type of document | 64 of 64 |
| Documents with every value right | 57 of 64 |
| Documents that passed without a mark | 54, and 51 of them were right in every value |
| Wrong values: marked / not marked | 23 / 13 |
| Time for one document | 3.9 s median, 7.9 s for 95% |
| AI cost | $0.00115 per document with claude-haiku-5-5 |

| Quality of the document | Right |
|---|---|
| PDF from a computer | 959 of 960 |
| Word file | 59 of 60 |
| Scan | 553 of 558 |
| Phone photo | 154 of 154 |
| Bad phone photo (faded, folded, coffee ring, few pixels) | 133 of 162 |

### How the accuracy was measured

[`testset/make.py`](testset/make.py) makes the documents and writes down the right answers: 26 documents for development, and 64 other ones for the test. There are many layouts, US, UK and EU formats, English, German and French papers, scans and photos. [`evals/run.py`](evals/run.py) reads each one with the real Claude API, and plain code compares every value. Spaces, capital letters and number formats don't count as mistakes.

The 64 test documents were read once, after the work on the reader was finished. I did not change the reader afterwards. All answers are in [`evals/results/test.json`](evals/results/test.json).

**What was wrong.** 29 of the 36 wrong values were in three bad photos. All three photos had yellow marks, but some wrong values in them had no mark of their own. So look at the whole document when a photo is bad. The others were categories (5) and brackets in the list of languages (2). In documents that passed without a mark there was no wrong amount, date or number.

These documents are made by a program. Your real papers will be different, so test some of them before you rely on it.

## Set it up in about 15 minutes

You need a server with Ubuntu and Docker (1 GB of memory is enough), a domain that points to it, open ports 80 and 443, and a [Claude API key](https://platform.claude.com/).

1. Get the code and create the passwords.
   ```bash
   git clone https://github.com/Aarseniev/ai-back-office.git /opt/ai-back-office
   cd /opt/ai-back-office
   bash deploy/setup.sh
   ```
2. Open `.env` and fill in `DOMAIN`, `COMPANY` and `ANTHROPIC_API_KEY`.
3. Start it.
   ```bash
   docker compose up -d --build
   ```
4. Add yourself. The password is shown once. The last word is `all`, `finance` or `people` (CVs).
   ```bash
   docker compose exec app python -m office.cli add-user you@company.com "Your Name" all
   docker compose exec app python -m office.cli check
   ```
5. Open `https://DOMAIN`, sign in and add a file from [`testset/special`](testset/special).

Daily backup with `crontab -e`: `15 3 * * * /opt/ai-back-office/deploy/backup.sh`. To put one back: `bash deploy/restore.sh backups/FILE`.

### Connect your accounts

After each change in `.env` run `docker compose up -d`, then `docker compose exec app python -m office.cli check`.

| What | How |
|---|---|
| Mailbox | Set `IMAP_HOST`, `IMAP_USER` and `IMAP_PASSWORD`. For Gmail use an app password and a label like `Invoices` as `IMAP_FOLDER`. |
| Google Drive | Create a Google service account, turn on the Drive and Sheets API, and save its key as `secrets/google.json` (readable for user 1000). Share the folder with the email address of this account and set `DRIVE_FOLDER_ID`. |
| Google Sheets | Make a sheet with the tabs `Invoices`, `Receipts`, `Candidates` and `Bank`, share it with the same account as editor and set `SHEET_ID`. Changed documents update their own row. |
| Telegram | Create a bot with @BotFather, write to it once, and set `TELEGRAM_TOKEN` and `TELEGRAM_CHAT`. |
| QuickBooks Online | Download the bills or bank file on the page "Numbers and files" and import it there. The accounts in `categories.json` have to exist in QuickBooks. |

### Manage people

```bash
docker compose exec app python -m office.cli users
docker compose exec app python -m office.cli password anna@company.com
docker compose exec app python -m office.cli block anna@company.com
```

## Monthly costs

| | |
|---|---|
| Claude, 1,000 documents like those in the test | about $1.15 |
| Small server | from about $5 to $10 |
| Gmail, Google Drive, Google Sheets, Telegram | $0 extra |

Prices were checked in December 2026 and can change.

## Tests

74 tests cover the checks, files, sign-in, roles, exports, retries, limits and the public demo. A second check installs everything in Docker on an empty machine, reads a document, restarts the database, restores a backup and blocks a person. Both run on [GitHub](https://github.com/Aarseniev/ai-back-office/actions) after each change, with a stand-in for Claude.

```bash
pip install -r requirements.txt -r tests/requirements.txt
TEST_DATABASE_URL=postgresql://postgres:test@localhost:5432/postgres python -m pytest
```

The tests delete the schema `office` in that database, so use an empty one.

**Not tested with the real service:** Gmail, Google Drive, Google Sheets, Telegram and the import into QuickBooks. The first four are tested with stand-ins that answer like the real ones. The QuickBooks files follow the format from its help pages.

## Built with

Python, Claude API, Postgres, Docker Compose, Caddy for HTTPS, Google Drive and Sheets API, IMAP, Telegram Bot API. The pages use plain JavaScript without a framework.

# GitHub Python Package Inventory

A simple, modular Python 3.11+ CLI application that prompts for a GitHub organization or repository URL, authenticates via **GitHub App OAuth Device Authorization Flow** (browser login — no Personal Access Token required), scans authorized **Python-only** repositories, and generates consolidated **Excel** and **CSV** package inventory reports.

---

## Project Architecture

```text
github_client/
    github_auth.py          # GitHub App OAuth Device Flow + secure keyring storage
    github_url_parser.py    # Interactive GitHub org/repo URL validation & parsing
    repository_discovery.py # Authenticated user check, org/repo discovery, filters
    github_api_client.py    # REST client with retries, rate-limit handling, pagination

repository_scanner/
    language_detector.py    # Python Primary / Python Mixed / Non-Python classification
    dependency_scanner.py   # Declared dependency parser (requirements.txt, pyproject.toml, setup.cfg, setup.py, Pipfile)
    import_scanner.py       # AST-based third-party import scanner (excludes stdlib & local modules)

dependency_analyzer/
    package_normalizer.py   # PEP 503 normalization + import-to-PyPI alias mapping
    version_analyzer.py     # Cross-repository consolidation & version conflict detection

reporting/
    excel_report.py         # Multi-sheet .xlsx report (Summary, Repositories, Inventory, Consolidated, Conflicts)
    csv_report.py           # Flat UTF-8 .csv package inventory report

config/
    config.yaml             # Configurable GitHub App settings, filters, and output paths

main.py                     # Interactive terminal application
```

---

## 1. GitHub App Registration & Configuration

Follow these steps once to register a GitHub App with minimum read-only permissions and Device Flow enabled:

1. Go to **GitHub Settings → Developer settings → GitHub Apps → New GitHub App** (or your Organization's **Settings → Developer settings → GitHub Apps**).
2. Fill in the basic fields:
   - **GitHub App name**: e.g., `Python Package Inventory Scanner`
   - **Homepage URL**: e.g., `https://github.com/your-org`
   - **Webhook**: Uncheck **Active** (webhooks are not needed).
3. Under **Identifying and authorizing users**:
   - Check **Enable Device Flow**.
   - (Optional) Check **Expire user authorization tokens** if your organization requires expiring tokens with refresh support.
4. Under **Repository permissions** (minimum necessary read-only access):
   - **Metadata**: `Read-only`
   - **Contents**: `Read-only`
5. Click **Create GitHub App**.
6. On the App's settings page, copy the **Client ID** (starts with `Iv1.` or `Iv23li...`).
   - **Do not** generate or store any private key or client secret — Device Flow uses only the public Client ID.
7. Install the GitHub App on your organization or selected repositories (**Install App** tab).

### Configure the Client ID

Either set it in `config/config.yaml`:

```yaml
github:
  client_id: "YOUR_ACTUAL_GITHUB_APP_CLIENT_ID"
  api_base_url: "https://api.github.com"
  web_base_url: "https://github.com"
```

Or pass it via an environment variable (recommended so you never commit your Client ID):

```bash
export GITHUB_APP_CLIENT_ID="YOUR_ACTUAL_GITHUB_APP_CLIENT_ID"
```

---

## 2. Installation

Requires **Python 3.11+**.

```bash
pip install -r requirements.txt
```

---

## 3. Execution Instructions

Run the interactive application:

```bash
python3 main.py
```

### What Happens Next

1. You are prompted to enter a GitHub URL:
   - Organization URL: `https://github.com/my-organization`
   - Repository URL: `https://github.com/my-organization/my-repository`
2. The app starts GitHub Device Authorization Flow, prints the verification URL and one-time user code, and opens your default web browser.
3. Log in to GitHub in your browser, enter the user code, and approve the app.
4. The app automatically receives the access token (stored securely in your OS keychain via `keyring`, never written to source code or logs), discovers authorized repositories, filters to Python repositories (`Python Primary` and `Python Mixed`), scans declared dependencies and inferred imports, detects version conflicts, and writes:
   - `output/python_package_inventory.xlsx`
   - `output/python_package_inventory.csv`

### Optional CLI Flags

```bash
# Force a fresh browser login instead of reusing the OS keyring token
python3 main.py --force-login

# Supply the URL directly (skips the interactive URL prompt)
python3 main.py --url https://github.com/my-organization/my-repository

# Use a custom config file
python3 main.py --config path/to/config.yaml
```

---

## 4. Running Unit Tests

```bash
pytest -v
```

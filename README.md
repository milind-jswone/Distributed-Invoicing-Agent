# Automated Purchase-to-Invoice Pipeline: Technical Architecture

This document provides a deep, technical breakdown of the Automated Purchase-to-Invoice Pipeline. It is intended for software engineers and developers responsible for maintaining, extending, or debugging the codebase.

## 1. High-Level Architecture

The system operates as a Flask-based webhook server that listens for incoming PDF documents from Microsoft Power Automate. Upon receiving a document, it orchestrates a multi-step pipeline across three external systems:
1. **Internal LLM Gateway (Gemini 2.5 Flash)**: Extracts structured data from unstructured PDF invoices.
2. **JOMS (JSW Order Management System)**: Creates and releases Dispatch Orders (Plant Supply).
3. **Zoho Books API (v3)**: Validates Sales Orders, verifies rates, generates Purchase Bills, creates Sales Invoices, injects dispatch addresses, and pushes to the government IRP for e-invoicing.

### Project Structure & Environment Management

Following modern Python best practices, the project uses a `.env` file to securely manage secrets and a `requirements.txt` file for dependency management.

```env
# Example .env structure
LLM_API_KEY="your_llm_api_key"
LLM_GATEWAY_URL="https://llm-playground.jswone.in/api/invoke"
JOMS_TOKEN="eyJhbGciOiJIUzUxMiJ9..."
ZOHO_CLIENT_ID="1000.XXXXX"
ZOHO_CLIENT_SECRET="yyyyy"
ZOHO_REFRESH_TOKEN="1000.zzzzz"
ZOHO_ORG_ID="60028778211"
```

The application uses `python-dotenv` to load these values dynamically at runtime, ensuring no hardcoded credentials exist in the source code.

---

## 2. Server Module (`server.py`)

The server acts as the primary orchestrator. It uses `Flask` to expose an HTTP endpoint (`/api/powerautomate`) that accepts JSON payloads containing a Base64-encoded PDF and a filename.

### Core Webhook & Validation Logic
When a payload is received, the server extracts the raw text and queries the LLM for JSON extraction. Immediately after extracting the Order Number, it performs a strict **Pre-Check Validation Gate**:

```python
po_id = zoho_manager._get_existing_po(so_id)
if po_id:
    # Fetch PO and check against PO rates
    target_order_data = po_response.json().get("purchaseorder", {})
else:
    # Fallback to SO rates if PO doesn't exist yet
    target_order_data = so_data

for i, sku in enumerate(extracted_skus):
    llm_rate = float(sku.get("rate", 0))
    target_rate = float(target_line_items[i].get("rate", 0))
    tax_percentage = float(target_line_items[i].get("tax_percentage", 0))
    target_rate_with_gst = target_rate * (1 + (tax_percentage / 100.0))
    
    if abs(target_rate - llm_rate) <= 1.0:
        pass # Matches base rate
    elif abs(target_rate_with_gst - llm_rate) <= 1.0:
        pass # Matches GST-inclusive rate! Allowed edge case.
    else:
        # Halt pipeline and report mismatch!
```
*Explanation*: The pipeline actively prevents processing if the Vendor Invoice rates do not match what is recorded in the Purchase Order. Crucially, if the vendor calculated their unit rate by dividing the Total (GST-inclusive) amount by quantity, the pipeline dynamically calculates the expected `target_rate_with_gst` using the `tax_percentage` on the line item. If the vendor matches the GST-inclusive rate, it is permitted to continue. Otherwise, it safely halts execution and relays the exact line-item discrepancy back to the Microsoft Teams channel.

---

## 3. LLM Extraction Engine (`llm.py`)

The `InvoiceExtractionEngine` uses `PyMuPDF` (fitz) to extract text from the PDF and sends it to the JSW Enterprise Gateway.

### Prompt Engineering
The system utilizes a highly constrained prompt requiring the LLM to return strictly valid JSON without Markdown formatting (`stream_mode: "passthrough"`). It extracts:
- `Order Number`
- `Invoice Total`
- `Vendor Name`
- `Line Items` (SKU, Qty, Rate, HSN Code)

---

## 4. JOMS Dispatch Manager (`erp.py`)

The `JomsDispatchManager` interacts with the legacy JOMS API to create Plant Supply records (Dispatch Orders).

### Checking Existing Records & Idempotency
To prevent duplicate dispatches, the system first queries the JOMS `requested-payments` endpoint. If a record already exists, it skips creation and force-releases the existing record. The payload perfectly mirrors the browser's Network tab, dynamically injecting capacities derived from the `oms/plant-supply/line-items` endpoint.

---

## 5. Zoho Books Engine (`zohobooks.py`)

The `ZohoBooksEngine` is the most complex module, handling OAuth2 token refreshing, data validation, and multi-stage document lifecycle creation.

### Strict Order Matching
When finding a Sales Order by its `order_number` string, the script avoids fuzzy substring matching (`in`) which could accidentally match an incomplete order number (e.g. `JOO-1234` falsely triggering on `JOO-JOPL-1147-1234F`). Instead, it uses strict suffix matching (`.endswith()`) against the Zoho Sales Order `salesorder_number` and `reference_number` fields.

### Dynamic Dispatch Address Override
When generating the final Sales Invoice, the system must set the `dispatch_address_id`. Because Zoho restricts API access to fetch addresses directly, the script queries the organization-level `/organization/address/dispatch` endpoint. It identifies the Plant Code (e.g. "Plant_Code-1007"), creates an Invoice Draft, and uses a specialized `_apply_dispatch_address_to_invoice` method to inject this address into the draft before marking it as Sent.

### Seller Order Number Mapping
During Sales Invoice creation, the engine maps custom fields dynamically. It extracts the standard `reference_number` from the original Sales Order (which houses the Seller Order Number) and pushes it into the Custom Field labeled `"Seller Order Number"` on the generated Sales Invoice.

### The "State Validation" Fix (Address Snapshots)
Zoho Books takes a frozen snapshot of the Customer's address when a Sales Order is created. If the original address was missing the `Country` field, pushing the resulting invoice to the government IRP fails with a `Provide the valid state` error (because state validation relies on country mapping). The script automatically patches the global Contact database to include "India", then forces the Sales Order to refresh its address snapshot via a stealth `PUT` request. The resulting Invoice inherits the fixed address, allowing the IRP push to succeed flawlessly.

### IRP E-Invoicing Push
Once the Invoice is fully formulated, checked, and marked as "Sent", a native Zoho endpoint pushes the finalized invoice to the Indian Government's IRP portal to generate an IRN (Invoice Reference Number) and QR Code.

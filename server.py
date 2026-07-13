from flask import Flask, request
import base64
import binascii
import json
import os
import re
import requests
import tempfile
import traceback
from dotenv import load_dotenv

from llm import InvoiceExtractionEngine
from erp import JomsDispatchManager
from zohobooks import ZohoBooksEngine

load_dotenv()

app = Flask(__name__)

extractor = InvoiceExtractionEngine(
    api_key=os.getenv("LLM_API_KEY"),
    gateway_url=os.getenv("LLM_GATEWAY_URL", "https://llm-playground.jswone.in/api/invoke"),
)

JOMS_TOKEN = os.getenv("JOMS_TOKEN")
ZOHO_CLIENT_ID = os.getenv("ZOHO_CLIENT_ID")
ZOHO_CLIENT_SECRET = os.getenv("ZOHO_CLIENT_SECRET")
ZOHO_REFRESH_TOKEN = os.getenv("ZOHO_REFRESH_TOKEN")
ZOHO_ORG_ID = os.getenv("ZOHO_ORG_ID", "60028778211")
ZOHO_TAX_ID_194Q = os.getenv("ZOHO_TAX_ID_194Q", "1704803000263997257")
ZOHO_REDIRECT_URI = os.getenv("ZOHO_REDIRECT_URI", "http://www.zoho.com/books")
WEBHOOK_SHARED_SECRET = os.getenv("POWER_AUTOMATE_SHARED_SECRET")

joms_manager = JomsDispatchManager(auth_token=JOMS_TOKEN)

REQUIRED_CONFIG_KEYS = [
    "LLM_API_KEY",
    "JOMS_TOKEN",
    "ZOHO_CLIENT_ID",
    "ZOHO_CLIENT_SECRET",
    "ZOHO_REFRESH_TOKEN",
    "ZOHO_ORG_ID",
]


def _is_authorized_request() -> bool:
    """Require Power Automate to send x-webhook-secret when a secret is configured."""
    if not WEBHOOK_SHARED_SECRET:
        return True
    provided_secret = request.headers.get("x-webhook-secret") or request.args.get("secret")
    return provided_secret == WEBHOOK_SHARED_SECRET


def _missing_config_keys():
    return [key for key in REQUIRED_CONFIG_KEYS if not os.getenv(key)]


@app.route("/healthz", methods=["GET"])
def healthz():
    return {"status": "ok"}, 200


def get_zoho_access_token():
    """Fetch a fresh Zoho access token for the current pipeline run."""
    print("[*] Asking Zoho for a fresh Access Token...")
    url = "https://accounts.zoho.in/oauth/v2/token"
    data = {
        "refresh_token": ZOHO_REFRESH_TOKEN,
        "client_id": ZOHO_CLIENT_ID,
        "client_secret": ZOHO_CLIENT_SECRET,
        "grant_type": "refresh_token",
        "redirect_uri": ZOHO_REDIRECT_URI,
    }
    try:
        response = requests.post(url, data=data, timeout=30)
        response_data = response.json()
        if "access_token" in response_data:
            print("[+] Fresh Zoho token acquired!")
            return response_data["access_token"]

        print(f"[!] Failed to get token: {response_data}")
    except Exception as e:
        print(f"[!] Network error getting Zoho token: {str(e)}")
    return None


def _extract_order_text(order_text):
    clean_order_text = order_text
    try:
        parsed = json.loads(order_text)
        if isinstance(parsed, dict) and "content" in parsed:
            clean_order_text = re.sub(r"<[^>]+>", " ", parsed["content"]).strip()
            print(f"[*] Parsed order text from HTML: '{clean_order_text}'")
    except (json.JSONDecodeError, TypeError):
        pass
    return clean_order_text


def _find_order_number(order_text, file_name):
    order_pattern = r"[A-Z0-9][A-Z0-9\-]{4,}[A-Z0-9]"
    order_match = re.search(order_pattern, order_text, re.IGNORECASE)
    if not order_match:
        order_match = re.search(order_pattern, file_name, re.IGNORECASE)
    return order_match.group(0).strip("-") if order_match else None


def _validate_rates(zoho_manager, so_id, extracted_json):
    so_url = f"{zoho_manager.base_url}/salesorders/{so_id}"
    so_response = requests.get(so_url, headers=zoho_manager.headers, params=zoho_manager.params, timeout=30)
    so_data = so_response.json().get("salesorder", {})

    po_id = zoho_manager._get_existing_po(so_id)
    if po_id:
        po_url = f"{zoho_manager.base_url}/purchaseorders/{po_id}"
        po_response = requests.get(po_url, headers=zoho_manager.headers, params=zoho_manager.params, timeout=30)
        target_order_data = po_response.json().get("purchaseorder", {})
        rate_label = "PO Rate"
    else:
        target_order_data = so_data
        rate_label = "PO Rate (from SO)"

    target_line_items = target_order_data.get("line_items", [])
    extracted_skus = extracted_json.get("skus", [])
    err_msg_lines = []

    for i, sku in enumerate(extracted_skus):
        llm_rate = float(sku.get("rate", 0))

        if i >= len(target_line_items):
            err_msg_lines.append(
                f"- **Item {i + 1} Mismatch:** Found extra item in vendor invoice not present in {rate_label.split(' ')[0]}."
            )
            continue

        target_rate = float(target_line_items[i].get("rate", 0))
        tax_percentage = float(target_line_items[i].get("tax_percentage", 0))
        target_rate_with_gst = target_rate * (1 + (tax_percentage / 100.0))

        if abs(target_rate - llm_rate) <= 1.0:
            continue
        if abs(target_rate_with_gst - llm_rate) <= 1.0:
            print(
                f"[*] Item {i + 1} Vendor Rate INR {llm_rate} matches {rate_label} + "
                f"{tax_percentage}% GST (INR {target_rate_with_gst:.2f}). Allowed."
            )
            continue

        err_msg_lines.append(
            f"- **Item {i + 1} Mismatch:** Vendor Rate INR {llm_rate} vs {rate_label} INR {target_rate} "
            f"(or INR {target_rate_with_gst:.2f} incl {tax_percentage}% GST)"
        )

    return err_msg_lines


def _create_or_release_dispatch(order_num, extracted_json):
    exists, existing_id, existing_ps_id = joms_manager.check_dispatch_exists(order_num)

    if exists:
        if existing_ps_id:
            joms_manager.release_existing_dispatch(existing_ps_id)
        return "[OK]", f"Dispatch Order already exists (ID: {existing_id})"

    line_item_data = joms_manager.get_order_line_items(order_num)
    if not line_item_data or "plantSupplyOrderLineItemsDTO" not in line_item_data:
        return "[FAIL]", "Failed to fetch JOMS line items"

    real_customer_order_id = joms_manager.get_real_customer_order_id(order_num)
    if not real_customer_order_id:
        print("[!] Warning: Dedicated endpoint failed. Falling back to line-items data.")
        real_customer_order_id = line_item_data.get("customerOrderId") or line_item_data.get("orderId")

    if not real_customer_order_id:
        first_item = line_item_data.get("plantSupplyOrderLineItemsDTO", [{}])[0]
        real_customer_order_id = first_item.get("sellerOrderId") or first_item.get("orderId")
        print(f"[!] DANGER: Falling back to Seller Order ID {real_customer_order_id}. This will likely cause a 500 error!")

    joms_seller_address_list = line_item_data.get("sellerAddress", [])
    if joms_seller_address_list:
        real_vendor_location_key = joms_seller_address_list[0].get("vendorLocationKey")
    else:
        real_vendor_location_key = None

    if not real_vendor_location_key:
        first_item = line_item_data["plantSupplyOrderLineItemsDTO"][0]
        real_vendor_location_key = first_item.get("sourceSellerVmId")

    if not real_vendor_location_key:
        print("[!] Warning: Could not find vendorLocationKey dynamically. Falling back to default.")
        real_vendor_location_key = "V1432-1567-JODL-1581"

    pincode_raw = extracted_json.get("seller_pincode")
    try:
        pincode_val = int(pincode_raw) if pincode_raw is not None else 0
    except (ValueError, TypeError):
        pincode_val = 0

    dynamic_seller_info = {
        "companyName": extracted_json.get("seller_name") or "",
        "addressString": extracted_json.get("seller_address") or "",
        "vendorLocationKey": real_vendor_location_key,
        "addressLine1": extracted_json.get("seller_address") or "",
        "addressLine2": "",
        "city": extracted_json.get("seller_city") or "",
        "district": extracted_json.get("seller_district") or "",
        "state": extracted_json.get("seller_state") or "",
        "pincode": pincode_val,
    }

    dynamic_items = []
    joms_products = line_item_data.get("plantSupplyOrderLineItemsDTO", [])
    for i, sku in enumerate(extracted_json.get("skus", [])):
        pdf_qty = sku.get("quantity", 0)
        if i < len(joms_products):
            curr_joms_product = joms_products[i]
        elif joms_products:
            curr_joms_product = joms_products[0]
        else:
            print(f"[!] Warning: No line items available in JOMS to map SKU {sku.get('item_name')}.")
            continue

        curr_line_id = curr_joms_product.get("lineItemId")
        curr_unit = curr_joms_product.get("measurementUnit", "MT")
        if curr_line_id is not None:
            dynamic_items.append(
                {
                    "lineItemId": curr_line_id,
                    "plannedQuantity": str(int(pdf_qty)),
                    "measurementUnit": curr_unit,
                    "totalLineItemQuantity": int(pdf_qty),
                }
            )

    success, new_ps_id = joms_manager.create_and_release_dispatch(
        real_customer_order_id,
        dynamic_items,
        extracted_json.get("total_invoice_amount", 0),
        dynamic_seller_info,
    )

    if success and new_ps_id == "ALREADY_RELEASED":
        return "[OK]", "Already Released"
    if success:
        return "[OK]", f"Created (psId: {new_ps_id})"
    return "[FAIL]", "Failed"


@app.route("/api/powerautomate", methods=["POST"])
def power_automate_webhook():
    if not _is_authorized_request():
        return "Unauthorized", 401

    data = request.get_json(silent=True)
    if not data:
        return "Error: No data received", 400

    missing_config = _missing_config_keys()
    if missing_config:
        print(f"[!] Missing required configuration: {', '.join(missing_config)}")
        return f"Server configuration error. Missing: {', '.join(missing_config)}", 500

    order_text = data.get("order_text", "")
    file_name = data.get("file_name", "invoice.pdf")
    file_bytes_b64 = data.get("file_bytes", "")
    temp_path = None

    print(f"\n[+] Power Automate triggered for: {file_name}")

    if not file_bytes_b64:
        return "Error: No file content received", 400

    fresh_zoho_token = None
    zoho_report = {}

    try:
        try:
            file_data = base64.b64decode(file_bytes_b64, validate=True)
        except (binascii.Error, ValueError):
            return "Error: Invalid base64 file content", 400

        with tempfile.NamedTemporaryFile(prefix="incoming_invoice_", suffix=".pdf", delete=False) as temp_file:
            temp_file.write(file_data)
            temp_path = temp_file.name

        print("[+] Extracting data from PDF...")
        extracted_json = extractor.process_documents(invoice_path=temp_path)

        clean_order_text = _extract_order_text(order_text)
        order_num = _find_order_number(clean_order_text, file_name)

        if not order_num:
            print("[!] Pipeline Halted: No valid order number found in text or filename.")
            joms_status_msg = "[WARN]"
            joms_check_text = "No valid order number found"
        else:
            print(f"[*] Found Order Number: {order_num}")
            print("\n[*] Validating amount against Zoho Books Sales Order...")

            fresh_zoho_token = get_zoho_access_token()
            if not fresh_zoho_token:
                return "[FAIL] Zoho Authentication Failed. Pipeline halted.", 500

            zoho_manager = ZohoBooksEngine(access_token=fresh_zoho_token, organization_id=ZOHO_ORG_ID)
            so_id = zoho_manager._find_sales_order(order_num)

            if not so_id:
                err_msg = (
                    f"**Pipeline Halted!**\n\n"
                    f"[FAIL] **Sales Order Not Found**\n"
                    f"Could not find Sales Order `{order_num}` in Zoho Books."
                )
                print(f"[!] {err_msg}")
                return err_msg, 200

            rate_errors = _validate_rates(zoho_manager, so_id, extracted_json)
            if rate_errors:
                err_msg = (
                    f"**Pipeline Halted!**\n\n"
                    f"[FAIL] **Rate Mismatch Detected**\n"
                    + "\n".join(rate_errors)
                    + "\n\nPlease review the invoice manually. Automated processing has been stopped."
                )
                print(f"[!] {err_msg}")
                return err_msg, 200

            joms_status_msg, joms_check_text = _create_or_release_dispatch(order_num, extracted_json)

            print("\n[*] Starting Zoho Books Pipeline...")
            zoho_success, zoho_report = zoho_manager.process_purchase_pipeline(
                order_number=order_num,
                llm_data=extracted_json,
                file_path=temp_path,
                tax_id_194q=ZOHO_TAX_ID_194Q,
            )

        if not fresh_zoho_token:
            zoho_report = {
                "SO is present on Zohobooks": "[FAIL]",
                "Created Purchase bill from SO": "[FAIL]",
                "Invoice created": "[FAIL]",
                "Push to IRP and mail sent": "[FAIL]",
            }

        checklist = (
            f"{joms_status_msg} {joms_check_text}\n\n"
            f"{zoho_report.get('SO is present on Zohobooks', '[FAIL]')} SO is present on Zohobooks\n\n"
            f"{zoho_report.get('Created Purchase bill from SO', '[FAIL]')} Created Purchase bill from SO\n\n"
            f"{zoho_report.get('Invoice created', '[FAIL]')} Invoice created\n\n"
            f"{zoho_report.get('Push to IRP and mail sent', '[FAIL]')} Push to IRP and mail sent"
        )

        return f"**Pipeline Execution Complete!**\n\n{checklist}", 200

    except Exception as e:
        print("\n[!!!] CRITICAL ERROR IN PIPELINE [!!!]")
        traceback.print_exc()
        return f"Error during processing: {str(e)}", 500

    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)
            print("[+] Temporary PDF file cleaned up.")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG") == "1")

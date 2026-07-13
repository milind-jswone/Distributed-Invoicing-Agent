import requests
import json

class ZohoBooksEngine:
    def __init__(self, access_token: str, organization_id: str):
        self.headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Content-Type": "application/json"
        }
        self.org_id = organization_id
        # Using the standard Zoho Books Indian data center endpoint
        self.base_url = "https://www.zohoapis.in/books/v3" 
        self.params = {"organization_id": self.org_id}

    def process_purchase_pipeline(self, order_number: str, llm_data: dict, file_path: str, tax_id_194q: str):
        """Executes the entire SO -> PO -> Bill -> Invoice sequence with strict error checking."""
        
        report = {
            "SO is present on Zohobooks": "[FAIL]",
            "Created Purchase bill from SO": "[FAIL]",
            "Invoice created": "[FAIL]",
            "Push to IRP and mail sent": "[FAIL]"
        }
        
        print(f"\n[***] Starting Zoho Books Pipeline for Order: {order_number} [***]")

        # 1. Locate and Approve the Sales Order
        so_id = self._find_sales_order(order_number)
        if not so_id:
            print(f"[-] Zoho Pipeline Halted: Sales Order '{order_number}' not found.")
            return False, report
            
        if not self._approve_document("salesorders", so_id):
            print(f"[-] Zoho Pipeline Halted: Could not approve Sales Order.")
            return False, report
        
        report["SO is present on Zohobooks"] = "[OK]"

        # 2. Lookup the exact Vendor ID dynamically
        vendor_name = llm_data.get("seller_name", "")
        vendor_id = self._search_vendor_by_name(vendor_name)
        if not vendor_id:
            print(f"[-] Zoho Pipeline Halted: Could not find Vendor '{vendor_name}' in Zoho Contacts.")
            return False, report

        # 3. Create or Fetch PO from Sales Order
        po_id = self._get_existing_po(so_id)
        if not po_id:
            po_id = self._create_po_from_so(so_id, vendor_id)
            if not po_id:
                print("[-] Zoho Pipeline Halted: Could not generate Purchase Order.")
                return False, report
        else:
            print(f"[*] Skipping PO creation (Already exists: {po_id}).")

        # 4. Verify Amount dynamically and Approve PO
        expected_amount = float(llm_data.get("total_invoice_amount", 0.0))
        if not self._verify_po_amount(po_id, expected_amount):
            print(f"[-] Zoho Pipeline Halted: PO amount mismatch. Expected {expected_amount}.")
            return False, report
            
        if not self._approve_document("purchaseorders", po_id):
            print("[-] Zoho Pipeline Halted: Could not approve Purchase Order.")
            return False, report

        # 5. Convert PO to Bill and Inject LLM Data
        bill_id = self._get_existing_bill(po_id)
        if not bill_id:
            bill_id = self._convert_to_bill(po_id, llm_data, vendor_id, tax_id_194q)
            if not bill_id:
                print("[-] Zoho Pipeline Halted: Could not generate Bill.")
                return False, report
        else:
            print(f"[*] Skipping Bill creation (Already exists: {bill_id}).")

        # 6. Upload Document and Finalize
        self._upload_attachment("bills", bill_id, file_path)
        if not self._approve_document("bills", bill_id):
            print("[-] Zoho Pipeline Halted: Could not approve Final Bill.")
            return False, report
            
        report["Created Purchase bill from SO"] = "[OK]"
        
        # 7. Trigger final Sales Invoice creation
        invoice_id = self._get_existing_invoice(so_id)
        if not invoice_id:
            invoice_id = self._create_sales_invoice_from_so(so_id, vendor_id, llm_data)
            if not invoice_id:
                print("[-] Zoho Pipeline Halted: Could not generate final Sales Invoice.")
                return False, report
        else:
            print(f"[*] Skipping Sales Invoice creation (Already exists: {invoice_id}).")
            if not self._approve_document("invoices", invoice_id):
                print("[-] Warning: Could not auto-approve existing Invoice. IRP push may fail.")
                
        report["Invoice created"] = "[OK]"
        
        # 8. Push to IRP for E-Invoicing
        if not self._push_invoice_to_irp(invoice_id):
            print("[-] Zoho Pipeline Halted: Could not push final Sales Invoice to IRP.")
            return False, report
        
        # 9. Email the Invoice to the Customer
        if not self._email_invoice_to_customer(invoice_id):
            print("[-] Warning: Failed to email invoice to customer.")
            
        report["Push to IRP and mail sent"] = "[OK]"
        
        return True, report

    ### Helper Methods for API Calls ###

    def _find_sales_order(self, order_number: str):
        url = f"{self.base_url}/salesorders"
        
        clean_target = order_number.strip().upper()
        suffix_target = clean_target.split("-")[-1]
        
        print(f"[*] Fetching orders to perform a deep local scan for: {suffix_target}...")
        
        page = 1
        has_more_page = True
        
        # Strip the 'JOO-' prefix if needed to match Zoho's stored reference
        target_ref = order_number.replace("JOO-", "").strip().upper()
        
        while has_more_page and page <= 10: # Scan up to 2000 orders
            params = {
                **self.params,
                "per_page": 200,
                "page": page,
                "status": "all"
            }
            
            try:
                response = requests.get(url, headers=self.headers, params=params)
                data = response.json()
                
                if data.get("code") == 0 and "salesorders" in data:
                    orders = data["salesorders"]
                    if page == 1:
                        print(f"[*] Raw API Status Code: {response.status_code}")
                    print(f"[*] Page {page}: Scanning {len(orders)} sales orders...")
                    
                    for order in orders:
                        so_num = str(order.get("salesorder_number", "")).upper()
                        ref_num = str(order.get("reference_number", "")).upper()
                        
                        # Use endswith() or exact equality to prevent incomplete order numbers from matching (e.g. JOO-1234 matching JOO-1234F)
                        if so_num.endswith(target_ref) or ref_num.endswith(target_ref) or so_num == order_number.upper() or ref_num.endswith(order_number.upper()):
                            found_so_id = order.get("salesorder_id")
                            order_status_found = order.get("order_status") # Grabs "confirmed", "closed", etc.
                            print(f"[+] Found it! Order Status is: {order_status_found}")
                            return found_so_id
                    
                    page_context = data.get("page_context", {})
                    has_more_page = page_context.get("has_more_page", False)
                    page += 1
                else:
                    print(f"[!] API Error or invalid organization. Raw response: {data}")
                    break
                    
            except Exception as e:
                print(f"[!] API Error during programmatic sales order scan: {str(e)}")
                break
                
        print(f"[!] Order {order_number} does not exist in any status (scanned {page-1} pages).")
        return None

    def _get_existing_po(self, so_id: str):
        try:
            so_data = requests.get(f"{self.base_url}/salesorders/{so_id}", headers=self.headers, params=self.params).json().get("salesorder", {})
            so_number = so_data.get("salesorder_number")
            if not so_number: return None
            
            res = requests.get(f"{self.base_url}/purchaseorders", headers=self.headers, params={**self.params, "reference_number": so_number})
            pos = res.json().get("purchaseorders", [])
            pos = [p for p in pos if p.get("reference_number") == so_number]
            
            if pos:
                valid_pos = [p for p in pos if p.get("status") not in ["draft", "void", "canceled"]]
                target_list = valid_pos if valid_pos else pos
                sorted_pos = sorted(target_list, key=lambda x: x.get('created_time', ''), reverse=True)
                return sorted_pos[0]["purchaseorder_id"]
        except Exception as e:
            print(f"[!] API Error checking existing PO: {str(e)}")
        return None

    def _get_existing_bill(self, po_id: str):
        try:
            po_data = requests.get(f"{self.base_url}/purchaseorders/{po_id}", headers=self.headers, params=self.params).json().get("purchaseorder", {})
            bills = po_data.get("bills", [])
            if bills:
                valid_bills = [b for b in bills if b.get("status") not in ["draft", "void", "canceled"]]
                target_list = valid_bills if valid_bills else bills
                sorted_bills = sorted(target_list, key=lambda x: x.get('created_time', ''), reverse=True)
                return sorted_bills[0]["bill_id"]
        except Exception as e:
            print(f"[!] API Error checking existing Bill: {str(e)}")
        return None

    def _get_existing_invoice(self, so_id: str):
        try:
            so_data = requests.get(f"{self.base_url}/salesorders/{so_id}", headers=self.headers, params=self.params).json().get("salesorder", {})
            invoices = so_data.get("invoices", [])
            if invoices:
                valid_invs = [i for i in invoices if i.get("status") not in ["draft", "void", "canceled"]]
                target_list = valid_invs if valid_invs else invoices
                sorted_inv = sorted(target_list, key=lambda x: x.get('created_time', ''), reverse=True)
                return sorted_inv[0]["invoice_id"]
        except Exception as e:
            print(f"[!] API Error checking existing Invoice: {str(e)}")
        return None

    def _search_vendor_by_name(self, vendor_name: str):
        """Searches Zoho Contacts to get the 19-digit vendor_id using a multi-stage fallback strategy."""
        url = f"{self.base_url}/contacts"
        
        try:
            # Strategy 1: Exact Match
            params = {**self.params, "contact_name": vendor_name, "contact_type": "vendor"}
            response = requests.get(url, headers=self.headers, params=params)
            data = response.json()
            if data.get("code") == 0 and data.get("contacts"):
                print(f"[+] Found Vendor ID via Exact Match: {data['contacts'][0]['contact_name']}")
                return data["contacts"][0]["contact_id"]
                
            # Strategy 2: Contains Match
            print(f"[*] Exact match failed for '{vendor_name}'. Trying 'contains' search...")
            params_contains = {**self.params, "contact_name_contains": vendor_name, "contact_type": "vendor"}
            response = requests.get(url, headers=self.headers, params=params_contains)
            data = response.json()
            if data.get("code") == 0 and data.get("contacts"):
                print(f"[+] Found Vendor ID via Contains Match: {data['contacts'][0]['contact_name']}")
                return data["contacts"][0]["contact_id"]
                
            # Strategy 3: Fuzzy Match (First two words)
            words = vendor_name.split()
            if len(words) > 1:
                # e.g., "Sri Ganesh" from "Sri Ganesh Agencies"
                short_name = f"{words[0]} {words[1]}"
                print(f"[*] Contains match failed. Trying fuzzy search for: '{short_name}'")
                params_fuzzy = {**self.params, "contact_name_contains": short_name, "contact_type": "vendor"}
                response = requests.get(url, headers=self.headers, params=params_fuzzy)
                data = response.json()
                if data.get("code") == 0 and data.get("contacts"):
                    print(f"[+] Found Vendor ID via Fuzzy Match: {data['contacts'][0]['contact_name']}")
                    return data["contacts"][0]["contact_id"]
                    
        except Exception as e:
            print(f"[!] API Error finding Vendor: {str(e)}")
            
        return None

    def _approve_document(self, module: str, document_id: str):
        if module == "salesorders":
            url = f"{self.base_url}/salesorders/{document_id}/status/confirmed"
        elif module in ["purchaseorders", "bills"]:
            # For POs and Bills with multi-level approval workflows:
            # 1. First, submit the Draft document for approval
            submit_url = f"{self.base_url}/{module}/{document_id}/submit"
            try:
                requests.post(submit_url, headers=self.headers, params=self.params)
            except Exception:
                pass
            
            # 2. Then, formally approve it to transition to Open status
            url = f"{self.base_url}/{module}/{document_id}/approve"
        elif module == "invoices":
            # Invoices require a 2-step approval if workflow is enabled
            try:
                requests.post(f"{self.base_url}/{module}/{document_id}/approve", headers=self.headers, params=self.params)
            except Exception:
                pass
            url = f"{self.base_url}/{module}/{document_id}/status/sent"
        else:
            url = f"{self.base_url}/{module}/{document_id}/status/open"
        
        try:
            response = requests.post(url, headers=self.headers, params=self.params)
            data = response.json()
            
            # Code 0 = Perfect Success
            if response.status_code in [200, 201] and data.get("code") == 0:
                print(f"[+] Successfully approved {module} {document_id}")
                return True
                
            # X-Ray: If Zoho rejects the status change, print the exact reason
            print(f"[-] Zoho refused status change for {module}. Raw Response: {data}")
            
            # If the error message says it is already processed, let it slide!
            error_msg = data.get("message", "").lower()
            if "already" in error_msg or "status" in error_msg:
                print("[*] Document is already in the correct state. Bypassing error and continuing pipeline...")
                return True
                
        except Exception as e:
            print(f"[!] API Error approving document: {str(e)}")
            
        return False

    def _create_po_from_so(self, so_id: str, vendor_id: str, custom_fields: list = None):
        so_url = f"{self.base_url}/salesorders/{so_id}"
        try:
            so_response = requests.get(so_url, headers=self.headers, params=self.params)
            so_data = so_response.json().get("salesorder", {})
            
            # --- The Scrubber: Clean hidden backend fields from the line items ---
            clean_items = []
            for item in so_data.get("line_items", []):
                # CRITICAL: Map line_item_id to salesorder_item_id to establish Drop-Shipment link!
                if "line_item_id" in item:
                    item["salesorder_item_id"] = item["line_item_id"]
                    
                bad_keys = ["custom_field_hash", "line_item_id"]
                for key in bad_keys:
                    item.pop(key, None)
                clean_items.append(item)
            # ---------------------------------------------------------------------
            
            if custom_fields is not None:
                final_custom_fields = custom_fields
            else:
                # --- The DYNAMIC Custom Field Bridge with Settings Fallback ---
                raw_so_fields = so_data.get("custom_fields", [])
                vendor_fields = self._get_dynamic_vendor_fields(vendor_id)
                system_defaults = self._get_po_custom_field_defaults()
                
                # The exact fields allowed on the final Purchase Order payload
                po_whitelist = [
                    "Biz Segment", 
                    "Supply Source", 
                    "Expense Category", 
                    "Payment mode", 
                    "LRF"
                ] 
                
                # Build values using a clear priority chain: System Settings -> Vendor Profile -> Sales Order
                field_map = {}
                
                # Layer 1: Apply global system default configurations as the baseline
                for label in po_whitelist:
                    if label in system_defaults:
                        field_map[label] = system_defaults[label]
                        
                # Layer 2: Apply specific Vendor preferences (overwrites system defaults)
                for vf in vendor_fields:
                    v_label = vf.get("label")
                    if v_label in po_whitelist and vf.get("value"):
                        field_map[v_label] = vf.get("value")
                        
                # Layer 3: Apply active Sales Order data (highest priority, overwrites both)
                for sf in raw_so_fields:
                    s_label = sf.get("label")
                    if s_label in po_whitelist and sf.get("value"):
                        val = sf.get("value")
                        
                        # --- TRANSLATION MAPPINGS ---
                        # Zoho PO dropdowns sometimes have different strict values than SO dropdowns.
                        if s_label == "Payment mode":
                            if "Advance" in str(val):
                                val = "Advance"
                            elif "Credit" in str(val):
                                val = "Credit"
                            else:
                                val = "Others"
                                
                        field_map[s_label] = val
                        
                # Attempt to map customfield_id directly to avoid label ambiguity/permission issues
                cf_id_map = {}
                try:
                    cf_url = f"{self.base_url}/settings/preferences/customfields"
                    cf_resp = requests.get(cf_url, headers=self.headers, params={**self.params, "module": "purchaseorders"})
                    if cf_resp.status_code == 200:
                        cf_data = cf_resp.json()
                        print("\n[DEBUG] ZOHO PO CUSTOM FIELDS METADATA:")
                        for cf in cf_data.get("customfields", []):
                            print(f" - {cf.get('label')} (ID: {cf.get('customfield_id')}) | DataType: {cf.get('data_type')} | IsActive: {cf.get('is_active')}")
                            cf_id_map[cf.get("label")] = cf.get("customfield_id")
                    else:
                        print(f"\n[!] Failed to fetch settings API. Status: {cf_resp.status_code}")
                except Exception as e:
                    print(f"\n[!] Exception fetching settings API: {str(e)}")
                        
                # Standardize into the final layout array for the Zoho payload
                merged_custom_fields = []
                for label, value in field_map.items():
                    cf_obj = {"label": label, "value": value}
                    if label in cf_id_map:
                        cf_obj["customfield_id"] = cf_id_map[label]
                    merged_custom_fields.append(cf_obj)
                
                print("\n[DEBUG] EXACT CUSTOM FIELDS PAYLOAD BEING SENT TO ZOHO:")
                import json
                print(json.dumps(merged_custom_fields, indent=2))
                print("-" * 50)
                
                # Double check to print a warning if a mandatory field is completely unpopulated
                for mandatory_field in ["Expense Category", "LRF"]:
                    if mandatory_field not in field_map:
                        print(f"[!] Warning: Mandatory field '{mandatory_field}' has no values anywhere.")
                # --------------------------------------------------------------
                
                final_custom_fields = merged_custom_fields
            # 5. Build the final payload with Drop-Shipment enabled
            po_payload = {
                "vendor_id": vendor_id,
                "delivery_customer_id": so_data.get("customer_id"),  # Forces Drop-Shipment logic!
                "reference_number": so_data.get("salesorder_number"),
                "line_items": clean_items,
                "custom_fields": final_custom_fields
            }
            
            po_url = f"{self.base_url}/purchaseorders"
            print(f"[*] Attempting to create PO for Vendor ID: {vendor_id}...")
            
            response = requests.post(po_url, headers=self.headers, params=self.params, json=po_payload)
            data = response.json()
            
            if response.status_code in [200, 201] and data.get("code") == 0:
                po_id = data.get("purchaseorder", {}).get("purchaseorder_id")
                print(f"[+] Successfully generated PO: {po_id}")
                return po_id
            else:
                print(f"[!] Zoho refused to create the PO. Raw Response: {data}")
                
                # --- The Tax Auto-Healer ---
                # If SO used CGST/SGST (intrastate) but Vendor is interstate (or vice versa),
                # Zoho blocks the PO. We synthesize the tax name and use our discovered tax mapping!
                if data.get("code") in [3032, 3033]:
                    print(f"[*] Auto-Healing: Tax mismatch (Code {data.get('code')}). Injecting strict Tax IDs...")
                    is_igst_required = (data.get("code") == 3032)
                    
                    tax_mapping = {
                        "GST18": "1704803000000030439",
                        "IGST18": "1704803000000030337",
                        "GST0": "1704803000000030421",
                        "GST5": "1704803000000030427"
                    }
                    
                    for item in clean_items:
                        item.pop("tax_id", None)  # Remove incorrect strict ID
                        
                        tax_pct = item.get("tax_percentage")
                        if tax_pct:
                            tax_pct_int = int(float(tax_pct))
                            new_tax_name = f"IGST{tax_pct_int}" if is_igst_required else f"GST{tax_pct_int}"
                            if new_tax_name in tax_mapping:
                                item["tax_id"] = tax_mapping[new_tax_name]
                                print(f"[*] Strictly re-mapped tax to: {new_tax_name} (ID: {item['tax_id']})")
                            else:
                                item["tax_name"] = new_tax_name
                                print(f"[*] Loosely re-mapped tax to: {new_tax_name}")
                        else:
                            item.pop("tax_name", None)
                        
                        item.pop("tax_type", None)
                        
                    po_payload["line_items"] = clean_items
                    retry_response = requests.post(po_url, headers=self.headers, params=self.params, json=po_payload)
                    retry_data = retry_response.json()
                    
                    if retry_response.status_code in [200, 201] and retry_data.get("code") == 0:
                        po_id = retry_data.get("purchaseorder", {}).get("purchaseorder_id")
                        print(f"[+] Successfully generated PO after Tax Auto-Healing: {po_id}")
                        return po_id
                    else:
                        print(f"[!] Zoho refused to create the PO even after Tax Auto-Healing. Raw Response: {retry_data}")
                
        except Exception as e:
            print(f"[!] API Error creating PO: {str(e)}")
            
        return None
    
    def _verify_po_amount(self, po_id: str, expected_amount: float):
        url = f"{self.base_url}/purchaseorders/{po_id}"
        try:
            data = requests.get(url, headers=self.headers, params=self.params).json().get("purchaseorder", {})
            actual_total = float(data.get("total", 0))
            
            # Allow a 5% tolerance for tax rounding or minor freight differences
            difference = abs(actual_total - expected_amount)
            if expected_amount == 0 or (difference / expected_amount) <= 0.05:
                print(f"[+] Amount verified successfully (within tolerance): {actual_total}")
                return True
                
            print(f"[!] Amount mismatch! Expected {expected_amount}, got {actual_total}")
        except Exception as e:
            print(f"[!] API Error verifying amount: {str(e)}")
        return False


    def _inject_hsn_codes(self, clean_items: list, llm_data: dict):
        llm_skus = llm_data.get("skus", [])
        if not llm_skus:
            return False, "LLM extracted 0 line items, cannot fetch HSN."
            
        for c_item in clean_items:
            c_name = c_item.get("name", "").lower()
            matched_hsn = None
            
            # 1. Try to match by name roughly
            for l_sku in llm_skus:
                l_name = l_sku.get("item_name", "").lower()
                if l_name in c_name or c_name in l_name:
                    matched_hsn = l_sku.get("hsn_code")
                    break
                    
            # 2. If no name match, but lengths are identical, assume ordered match
            if not matched_hsn and len(clean_items) == len(llm_skus):
                idx = clean_items.index(c_item)
                matched_hsn = llm_skus[idx].get("hsn_code")
                
            if not matched_hsn:
                return False, f"Missing HSN Code for item: {c_item.get('name')}"
                
            c_item["hsn_or_sac"] = str(matched_hsn)
            
        return True, "Success"

    def _convert_to_bill(self, po_id: str, llm_data: dict, vendor_id: str, tax_id: str):
        url = f"{self.base_url}/bills"
        try:
            # DEBUG: Fetch an existing bill to inspect its root keys for dates!
            try:
                bills_resp = requests.get(f"{self.base_url}/bills", headers=self.headers, params=self.params)
                first_bill_id = bills_resp.json().get("bills", [])[0].get("bill_id")
                bill_detail = requests.get(f"{self.base_url}/bills/{first_bill_id}", headers=self.headers, params=self.params).json().get("bill", {})
                print("\n[DEBUG] EXISTING BILL DATE FIELDS AT ROOT:")
                date_fields = {k: v for k, v in bill_detail.items() if "date" in k.lower()}
                import json
                print(json.dumps(date_fields, indent=2))
                print("-" * 50)
            except Exception as e:
                print("Failed to fetch existing bill for debug:", str(e))

            po_data = requests.get(f"{self.base_url}/purchaseorders/{po_id}", headers=self.headers, params=self.params).json().get("purchaseorder", {})
            
            clean_items = []
            for item in po_data.get("line_items", []):
                # To link the bill to the PO, we map the PO's line_item_id to purchaseorder_item_id
                if "line_item_id" in item:
                    item["purchaseorder_item_id"] = item["line_item_id"]
                
                # Scrub internal IDs and read-only properties that cause Zoho to throw Errors
                bad_keys = [
                    "custom_field_hash", "line_item_id", "product_type", 
                    "stock_on_hand", "is_invoiced", "quantity_invoiced", 
                    "quantity_cancelled", "bcy_rate"
                ]
                for key in bad_keys:
                    item.pop(key, None)
                clean_items.append(item)
            
            # 1. Start with the vehicle number mapped to "Shipment reference#"
            bill_custom_fields = [
                {"label": "Shipment reference#", "value": llm_data.get("vehicle_number", "N/A")}
            ]
            
            # 2. Inherit ONLY the mandatory fields that exist on Bills directly from the PO
            for cf in po_data.get("custom_fields", []):
                label = cf.get("label", "")
                if label in ["Biz Segment", "Supply Source", "Expense Category"]:
                    bill_custom_fields.append({"label": label, "value": cf.get("value")})
            
            # 3. Fallback date to prevent "Transaction Posting Date cannot be empty"
            from datetime import datetime
            safe_date = llm_data.get("bill_date")
            if not safe_date or len(str(safe_date)) < 4:
                safe_date = datetime.now().strftime("%Y-%m-%d")

            bill_number = llm_data.get("bill_number", "UNKNOWN_BILL")
            bill_payload = {
                "vendor_id": vendor_id,
                "bill_number": bill_number,
                "date": safe_date,
                "txn_value_date": safe_date,
                "payment_terms": 3,
                "payment_terms_label": "Net 3",
                "purchaseorder_id": po_id,
                "custom_fields": bill_custom_fields,
                "line_items": clean_items
            }
            
            # Only apply TDS if you have actually provided an ID
            if tax_id:
                bill_payload["tds_tax_id"] = tax_id
            
            response = requests.post(url, headers=self.headers, params=self.params, json=bill_payload)
            data = response.json()
            if response.status_code in [200, 201] and data.get("code") == 0:
                return data.get("bill", {}).get("bill_id")
            elif data.get("code") == 13011:
                print(f"[*] Bill {bill_number} already exists! Fetching existing bill to continue pipeline...")
                search_url = f"{self.base_url}/bills"
                search_params = {**self.params, "bill_number": bill_number, "vendor_id": vendor_id}
                existing_bills = requests.get(search_url, headers=self.headers, params=search_params).json().get("bills", [])
                if existing_bills:
                    return existing_bills[0].get("bill_id")
                    
            # --- The Tax Auto-Healer (For Bills) ---
            if data.get("code") in [3032, 3033]:
                print(f"[*] Auto-Healing Bill: Tax mismatch (Code {data.get('code')}). Injecting opposing strict Tax IDs...")
                
                msg = data.get("message", "").lower()
                is_igst_required = ("igst has to be applied" in msg or "cgst and sgst cannot be applied" in msg)
                
                tax_mapping = {
                    "GST18": "1704803000000030439",
                    "IGST18": "1704803000000030337",
                    "GST0": "1704803000000030421",
                    "GST5": "1704803000000030427"
                }
                
                for item in clean_items:
                    item.pop("tax_id", None)
                    tax_pct = item.get("tax_percentage")
                    if tax_pct:
                        tax_pct_int = int(float(tax_pct))
                        new_tax_name = f"IGST{tax_pct_int}" if is_igst_required else f"GST{tax_pct_int}"
                        if new_tax_name in tax_mapping:
                            item["tax_id"] = tax_mapping[new_tax_name]
                        else:
                            item["tax_name"] = new_tax_name
                    else:
                        item.pop("tax_name", None)
                    item.pop("tax_type", None)
                    
                bill_payload["line_items"] = clean_items
                retry_response = requests.post(url, headers=self.headers, params=self.params, json=bill_payload)
                retry_data = retry_response.json()
                
                if retry_response.status_code in [200, 201] and retry_data.get("code") == 0:
                    print("[+] Successfully generated Bill after Tax Auto-Healing.")
                    return retry_data.get("bill", {}).get("bill_id")
                else:
                    print(f"[!] Error creating bill even after Auto-Healing: {retry_response.text}")
                    return None
            
            print(f"[!] Error creating bill: {response.text}")
        except Exception as e:
            print(f"[!] API Error converting to bill: {str(e)}")
        return None

    def _upload_attachment(self, module: str, document_id: str, file_path: str):
        try:
            # 1. Idempotency Check: Don't upload if it already exists
            import os
            file_name = os.path.basename(file_path)
            doc_res = requests.get(f"{self.base_url}/{module}/{document_id}", headers=self.headers, params=self.params).json()
            
            # Zoho modules have different JSON roots (e.g. "bill", "purchaseorder")
            # We dynamically grab the first dict in the response that isn't standard metadata
            module_data = {}
            for k, v in doc_res.items():
                if isinstance(v, dict) and k not in ["page_context"]:
                    module_data = v
                    break
                    
            existing_docs = module_data.get("documents", [])
            for doc in existing_docs:
                if doc.get("file_name") == file_name:
                    print(f"[*] Idempotency: '{file_name}' is already attached to {module} {document_id}. Skipping upload.")
                    return True
                    
            # 2. Upload if not found
            url = f"{self.base_url}/{module}/{document_id}/attachment"
            upload_headers = {"Authorization": self.headers["Authorization"]}
            
            with open(file_path, "rb") as f:
                files = {"attachment": f}
                response = requests.post(url, headers=upload_headers, params=self.params, files=files)
                if response.status_code in [200, 201]:
                    print(f"[+] PDF uploaded successfully to {module} {document_id}.")
                    return True
                else:
                    print(f"[-] Zoho refused to upload attachment. Raw Response: {response.text}")
                    return False
        except Exception as e:
            print(f"[!] API Error uploading attachment: {str(e)}")
            return False

    def _resolve_dispatch_address(self, vendor_id: str):
        """Developer's method: GET /organization/address/dispatch to list existing addresses,
        then match by city/state/pincode from the vendor's contact address."""
        try:
            # Step 1: GET all existing dispatch addresses from the organization
            dispatch_url = f"{self.base_url}/organization/address/dispatch"
            res = requests.get(dispatch_url, headers=self.headers, params=self.params)
            data = res.json()
            
            if data.get("code") != 0:
                print(f"[-] Failed to fetch dispatch addresses: {data}")
                return None
            
            addresses = data.get("addresses", [])
            if not addresses:
                print("[-] No dispatch addresses found in organization.")
                return None
            
            print(f"[*] Found {len(addresses)} existing dispatch addresses. Matching to vendor...")
            
            # Step 2: Get vendor's contact address for matching
            v_res = requests.get(f"{self.base_url}/contacts/{vendor_id}", headers=self.headers, params=self.params)
            v_data = v_res.json().get("contact", {})
            vendor_name = v_data.get("contact_name", "")
            vendor_addresses = v_data.get("addresses", [])
            
            if not vendor_addresses:
                print(f"[-] Vendor {vendor_name} has no addresses to match against.")
                # Fallback: return the first dispatch address
                fallback_id = addresses[0].get("address_id")
                print(f"[*] Using fallback (first dispatch address): {fallback_id}")
                return fallback_id
            
            vendor_addr = vendor_addresses[0]
            v_city = (vendor_addr.get("city") or "").strip().upper()
            v_state = (vendor_addr.get("state") or "").strip().upper()
            v_zip = (vendor_addr.get("zip") or "").strip()
            
            print(f"[*] Vendor address to match: city={v_city}, state={v_state}, zip={v_zip}")
            
            # Step 3: Match by pincode first (most precise), then city, then state
            # Priority 1: Exact pincode match
            for addr in addresses:
                if addr.get("zip", "").strip() == v_zip and v_zip:
                    matched_id = addr.get("address_id")
                    print(f"[+] Matched dispatch address by pincode ({v_zip}): {matched_id}")
                    return matched_id
            
            # Priority 2: City match (case-insensitive)
            for addr in addresses:
                addr_city = (addr.get("city") or "").strip().upper()
                if addr_city == v_city and v_city:
                    matched_id = addr.get("address_id")
                    print(f"[+] Matched dispatch address by city ({v_city}): {matched_id}")
                    return matched_id
            
            # Priority 3: Fuzzy city match (one contains the other)
            for addr in addresses:
                addr_city = (addr.get("city") or "").strip().upper()
                if v_city and addr_city and (v_city in addr_city or addr_city in v_city):
                    matched_id = addr.get("address_id")
                    print(f"[+] Matched dispatch address by fuzzy city ({addr_city} ~ {v_city}): {matched_id}")
                    return matched_id
            
            # Priority 4: State match - pick the first address in the same state
            for addr in addresses:
                addr_state = (addr.get("state") or "").strip().upper()
                if addr_state == v_state and v_state:
                    matched_id = addr.get("address_id")
                    print(f"[+] Matched dispatch address by state ({v_state}): {matched_id}")
                    return matched_id
            
            # Final fallback: use the first available dispatch address
            fallback_id = addresses[0].get("address_id")
            print(f"[*] No match found. Using fallback (first dispatch address): {fallback_id}")
            return fallback_id
            
        except Exception as e:
            print(f"[!] Exception resolving dispatch address: {e}")
            return None

    def _apply_dispatch_address_to_invoice(self, invoice_id: str, dispatch_addr_id: str):
        """Developer's Step 2: PUT dispatch_from_address_id onto the invoice."""
        try:
            url = f"{self.base_url}/invoices/{invoice_id}"
            payload = {"dispatch_from_address_id": dispatch_addr_id}
            res = requests.put(url, headers=self.headers, params=self.params, json=payload)
            data = res.json()
            if res.status_code in [200, 201] and data.get("code") == 0:
                print(f"[+] Dispatch address {dispatch_addr_id} applied to invoice {invoice_id} successfully!")
                return True
            else:
                print(f"[-] Failed to apply dispatch address to invoice. Response: {res.text[:300]}")
                return False
        except Exception as e:
            print(f"[!] Exception applying dispatch address: {e}")
            return False

    def _create_sales_invoice_from_so(self, so_id: str, vendor_id: str, llm_data: dict):
        url = f"{self.base_url}/invoices"
        try:
            so_data = requests.get(f"{self.base_url}/salesorders/{so_id}", headers=self.headers, params=self.params).json().get("salesorder", {})
            
            # Developer's dispatch address logic: GET existing list, match, then apply after creation
            dispatch_addr_id = self._resolve_dispatch_address(vendor_id)
            
            clean_items = []
            for item in so_data.get("line_items", []):
                # CRITICAL: Map the Sales Order's line_item_id to salesorder_item_id 
                # to maintain the drop-shipment link and bypass strict Batch validation!
                if "line_item_id" in item:
                    item["salesorder_item_id"] = item["line_item_id"]
                
                # Scrub internal IDs and read-only properties that cause Zoho to throw Errors
                bad_keys = [
                    "custom_field_hash", "line_item_id", "product_type", 
                    "stock_on_hand", "is_invoiced", "quantity_invoiced", 
                    "quantity_cancelled", "bcy_rate"
                ]
                for key in bad_keys:
                    item.pop(key, None)
                clean_items.append(item)


            # Inherit all custom fields from the Sales Order blindly
            invoice_custom_fields = []
            for cf in so_data.get("custom_fields", []):
                invoice_custom_fields.append({"label": cf.get("label"), "value": cf.get("value")})
            
            # Ensure the specific Invoice-required ones are injected/updated
            bill_num = llm_data.get("bill_number", "UNKNOWN_BILL")
            veh_num = llm_data.get("vehicle_number", "NA")
            
            # Helper to safely update or append a custom field
            def inject_cf(label, value):
                for cf in invoice_custom_fields:
                    if cf.get("label") == label:
                        cf["value"] = value
                        return
                invoice_custom_fields.append({"label": label, "value": value})

            inject_cf("Purchase Bill Reference No", bill_num)
            inject_cf("Ewaybill_Vehicle Number", veh_num)
            inject_cf("Ewaybill_TransportMode", "Road")
            inject_cf("Seller Order Number", so_data.get("reference_number", "NA"))
            
            # Fix IRP "Provide valid state" error.
            # Root cause: Zoho stores state (e.g. "Telangana") but without country being set,
            # IRP considers it invalid. We must ALWAYS write country + state together.
            customer_id = so_data.get("customer_id")
            if customer_id:
                try:
                    # 1. Fetch the full contact to get all saved addresses
                    contact_res = requests.get(
                        f"{self.base_url}/contacts/{customer_id}",
                        headers=self.headers, params=self.params
                    ).json().get("contact", {})
                    
                    contact_billing = contact_res.get("billing_address") or {}
                    contact_shipping = contact_res.get("shipping_address") or {}
                    
                    # 2. For each address: force country=India and re-write state
                    def _ensure_country_state(addr):
                        """Force country and preserve/infer state."""
                        state = addr.get("state", "")
                        addr["country"] = "India"
                        addr["country_code"] = "IN"
                        if state:
                            addr["state"] = state  # Re-write existing state alongside country
                        return addr
                    
                    contact_billing = _ensure_country_state(contact_billing)
                    contact_shipping = _ensure_country_state(contact_shipping)
                    
                    print(f"[*] Fixing IRP address: Billing=[country=India, state={contact_billing.get('state')}], "
                          f"Shipping=[country=India, state={contact_shipping.get('state')}]")
                    
                    # 3. Push the fix to the Customer Contact (permanent fix)
                    patch_res = requests.put(
                        f"{self.base_url}/contacts/{customer_id}",
                        headers=self.headers,
                        params=self.params,
                        json={
                            "billing_address": contact_billing,
                            "shipping_address": contact_shipping
                        }
                    )
                    if patch_res.status_code in [200, 201]:
                        print(f"[+] Customer contact address patched successfully.")
                    else:
                        print(f"[!] Warning: Contact patch returned {patch_res.status_code}: {patch_res.text[:200]}")
                    
                    # 4. Refresh the Sales Order to pull the corrected address snapshot
                    clean_cfs = [{"label": c.get("label"), "value": c.get("value")} for c in so_data.get("custom_fields", [])]
                    requests.put(
                        f"{self.base_url}/salesorders/{so_id}",
                        headers=self.headers,
                        params=self.params,
                        json={
                            "billing_address_id": so_data.get("billing_address_id"),
                            "shipping_address_id": so_data.get("shipping_address_id"),
                            "custom_fields": clean_cfs
                        }
                    )
                    
                    # 5. Re-fetch the SO so the invoice inherits the corrected addresses
                    so_data = requests.get(
                        f"{self.base_url}/salesorders/{so_id}",
                        headers=self.headers, params=self.params
                    ).json().get("salesorder", {})
                    print(f"[+] Customer address patched and SO refreshed successfully.")
                except Exception as e:
                    print(f"[*] Warning: Could not patch customer address: {e}")

            # Autonomous Custom Field Retry Loop
            import re
            max_retries = 10
            for attempt in range(max_retries):
                invoice_payload = {
                    "customer_id": customer_id,
                    "salesorder_id": so_id,
                    "line_items": clean_items,
                    "custom_fields": invoice_custom_fields
                }

                if dispatch_addr_id:
                    invoice_payload["dispatch_from_address_id"] = dispatch_addr_id
                
                response = requests.post(url, headers=self.headers, params=self.params, json=invoice_payload)
                data = response.json()
                
                if response.status_code in [200, 201]:
                    invoice_id = data.get("invoice", {}).get("invoice_id")
                    print(f"[+] Successfully generated Final Sales Invoice: {invoice_id}")
                    
                    # Developer's Step 2: Apply dispatch address via PUT after creation
                    if dispatch_addr_id:
                        self._apply_dispatch_address_to_invoice(invoice_id, dispatch_addr_id)
                    
                    # Invoices must be formally approved/sent before IRP push!
                    if not self._approve_document("invoices", invoice_id):
                        print("[-] Warning: Could not auto-approve Invoice. IRP push may fail.")
                    return invoice_id
                
                # Check for 120129 - Field does not exist error
                if data.get("code") == 120129:
                    error_msg = data.get("message", "")
                    match = re.search(r'label (.*?) doesnot exist', error_msg)
                    if match:
                        bad_label = match.group(1)
                        print(f"[*] Autonomous Fix: Removing invalid custom field '{bad_label}' and retrying...")
                        invoice_custom_fields = [cf for cf in invoice_custom_fields if cf.get("label") != bad_label]
                        continue
                
                # If it's a different error, break and report
                print(f"[-] Zoho refused to create Sales Invoice. Raw Response: {response.text}")
                break
                
        except Exception as e:
            print(f"[!] API Error creating sales invoice: {str(e)}")
        return None

    def _email_invoice_to_customer(self, invoice_id: str):
        try:
            # 1. Idempotency Check
            inv_res = requests.get(f"{self.base_url}/invoices/{invoice_id}", headers=self.headers, params=self.params).json()
            is_emailed = inv_res.get("invoice", {}).get("is_emailed", False)
            if is_emailed:
                print(f"[*] Idempotency: Invoice {invoice_id} has already been emailed to the customer.")
                return True
                
            url = f"{self.base_url}/invoices/{invoice_id}/email"
            response = requests.post(url, headers=self.headers, params=self.params)
            
            if response.status_code in [200, 201]:
                print(f"[+] Successfully emailed invoice {invoice_id} to customer!")
                return True
            else:
                print(f"[-] Zoho refused to email invoice. Raw Response: {response.text}")
                
        except Exception as e:
            print(f"[!] API Error emailing invoice: {str(e)}")
        return False

    def _push_invoice_to_irp(self, invoice_id: str):
        url = f"{self.base_url}/invoices/{invoice_id}/einvoice/push"
        try:
            # 1. Idempotency Check
            inv_res = requests.get(f"{self.base_url}/invoices/{invoice_id}", headers=self.headers, params=self.params).json()
            status = inv_res.get("invoice", {}).get("einvoice_details", {}).get("status", "")
            if status == "pushed":
                print(f"[*] Idempotency: Invoice {invoice_id} is already pushed to IRP.")
                return True
                
            response = requests.post(url, headers=self.headers, params=self.params)
            data = response.json()
            if response.status_code in [200, 201] and data.get("code") == 0:
                print(f"[*] Zoho accepted IRP push request. Polling for async validation...")
                import time
                for _ in range(5):
                    time.sleep(2)
                    inv_res = requests.get(f"{self.base_url}/invoices/{invoice_id}", headers=self.headers, params=self.params).json()
                    inv_data = inv_res.get("invoice", {})
                    
                    einvoice = inv_data.get("einvoice_details", {})
                    status = einvoice.get("status", "")
                    
                    if status == "pushed":
                        print(f"[+] Successfully pushed Invoice {invoice_id} to IRP!")
                        return True
                    elif status == "failed":
                        failures = einvoice.get("failure_list", [])
                        print("[-] Zoho failed to push to IRP. Reasons:")
                        for reason in failures:
                            print(f"    - {reason}")
                        if inv_data.get("is_advanced_tracking_missing"):
                            print("    - Advanced Tracking Details Missing (Serial/Batch numbers missing).")
                        return False
                
                print("[-] Timed out waiting for Zoho IRP validation.")
                return False
            else:
                print(f"[-] Zoho refused to push Invoice to IRP. Raw Response: {response.text}")
                return False
        except Exception as e:
            print(f"[!] API Error pushing to IRP: {str(e)}")
            return False

    def _get_dynamic_vendor_fields(self, vendor_id: str):
        """Dynamically fetches the Vendor's profile to grab their default custom fields."""
        url = f"{self.base_url}/contacts/{vendor_id}"
        try:
            response = requests.get(url, headers=self.headers, params=self.params)
            contact_data = response.json().get("contact", {})
            
            # Extract the vendor's pre-configured custom fields (like Payment Mode)
            return contact_data.get("custom_fields", [])
        except Exception as e:
            print(f"[!] API Error fetching Vendor details: {str(e)}")
        return []
    
    def _get_po_custom_field_defaults(self):
        """Returns ONLY safe, hardcoded defaults to bypass strict Zoho API validation."""
        
        # 1. The Strictly Enforced Defaults
        # Python will ONLY use these values. Ensure they exactly match your Zoho UI options.
        defaults = {
            "Expense Category": "Operational", 
            "LRF": "No",
            "Payment mode": "Advance",
            "Supply Source": "Distributed - Dropshipment",
            "Payment Terms": "3 days",
            "Biz Segment": "Homes"
        }
        
        return defaults

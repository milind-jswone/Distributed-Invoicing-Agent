import re
with open('zohobooks.py', 'r', encoding='utf-8') as f:
    content = f.read()

content = re.sub(
r'            return False\n\n                if "line_item_id" in item:',
r'''            return False

    def _create_dispatch_address_from_vendor(self, vendor_id: str):
        """As per developer instruction: Hit /organization/address/dispatch to create/sync address and get ID."""
        try:
            v_res = requests.get(f"{self.base_url}/contacts/{vendor_id}", headers=self.headers, params=self.params)
            v_data = v_res.json().get("contact", {})
            vendor_name = v_data.get("contact_name", f"Vendor_{vendor_id}")
            
            addresses = v_data.get("addresses", [])
            primary_addr = addresses[0] if addresses else {}
            
            payload = {
                "company_name": vendor_name[:100],
                "attention": vendor_name[:100],
                "address": primary_addr.get("address") or "NA",
                "street2": primary_addr.get("street2") or "",
                "city": primary_addr.get("city") or "Mumbai",
                "state_code": primary_addr.get("state") or "Maharashtra",
                "zip": primary_addr.get("zip") or "400001",
                "country": primary_addr.get("country") or "India",
                "fax": primary_addr.get("fax") or "",
                "phone": primary_addr.get("phone") or ""
            }
            
            print(f"[*] Executing developer's Organization Dispatch sync for vendor {vendor_name}...")
            url = f"{self.base_url}/organization/address/dispatch"
            res = requests.post(url, headers=self.headers, params=self.params, json=payload)
            data = res.json()
            
            if res.status_code in [200, 201] and data.get("code") == 0:
                new_id = data.get("dispatch_address", {}).get("dispatch_address_id")
                print(f"[+] Successfully synced dispatch address: {new_id}")
                return new_id
            else:
                print(f"[-] Developer Dispatch Sync Failed. Raw Response: {res.text}")
                return None
        except Exception as e:
            print(f"[!] Exception during developer dispatch sync: {e}")
            return None

    def _create_sales_invoice_from_so(self, so_id: str, vendor_id: str, llm_data: dict):
        url = f"{self.base_url}/invoices"
        try:
            so_data = requests.get(f"{self.base_url}/salesorders/{so_id}", headers=self.headers, params=self.params).json().get("salesorder", {})
            
            # Auto-resolve Dispatch From Address per developer instruction (POST to /organization/address/dispatch)
            dispatch_addr_id = self._create_dispatch_address_from_vendor(vendor_id)
            
            clean_items = []
            for item in so_data.get("line_items", []):
                # CRITICAL: Map the Sales Order's line_item_id to salesorder_item_id 
                # to maintain the drop-shipment link and bypass strict Batch validation!
                if "line_item_id" in item:''', content)

with open('zohobooks.py', 'w', encoding='utf-8') as f:
    f.write(content)
print('Fixed!')

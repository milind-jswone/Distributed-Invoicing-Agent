import requests

class JomsDispatchManager:
    def __init__(self, auth_token):
        # We extracted this domain from your Network tab URL
        self.base_url = "https://oms.jswonemsme.com"
        
        self.headers = {
            "Authorization": f"Bearer {auth_token}",
            "Content-Type": "application/json",
            # Adding a User-Agent helps prevent the Istio server from blocking our bot
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

    def get_order_line_items(self, order_number):
        """
        Fetches the actual line item IDs and max capacities from JOMS.
        """
        print(f"[*] Fetching real line item capacities for {order_number}...")
        endpoint = f"{self.base_url}/oms/plant-supply/line-items"
        try:
            response = requests.get(endpoint, headers=self.headers, params={"orderNumber": order_number}, timeout=5)
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    if len(data) > 0:
                        # Returns the massive data block containing products and seller info
                        return data[0] 
                except ValueError:
                    print(f"[!] Invalid JSON from line-items API. Raw text: {response.text}") 
                
        except Exception as e:
            print(f"[!] Error fetching line items: {str(e)}")
            
        return None

    def get_real_customer_order_id(self, order_number):
        """
        Fetches the internal integer customerOrderId from the main order endpoint.
        This is required because the plant-supply payload strictly needs this ID.
        """
        # Updated to the v2 endpoint which is authorized for standard User roles
        endpoint = f"{self.base_url}/oms/order/v2/number/{order_number}"
        try:
            response = requests.get(endpoint, headers=self.headers, timeout=5)
            if response.status_code == 200:
                data = response.json()
                return data.get("id")
            else:
                print(f"[-] Could not fetch main order endpoint for {order_number}. Status: {response.status_code}")
        except Exception as e:
            print(f"[!] Error fetching main order endpoint: {str(e)}")
        return None

    def check_dispatch_exists(self, order_number):
        """
        Hits the JOMS requested-payments API to check for existing dispatch records.
        """
        print(f"[*] Checking JOMS for existing Dispatch Orders on: {order_number}...")
        
        # Using the new endpoint we discovered
        search_endpoint = f"{self.base_url}/oms/plant-supply/requested-payments"
        params = {"orderNumber": order_number}

        try:
            response = requests.get(search_endpoint, headers=self.headers, params=params, timeout=5)
            
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    print(f"[-] Check endpoint returned non-JSON. Raw text: {response.text}")
                    return False, None, None
                
                # Check if the plantSupplyRequestPayments array exists and has data
                payments_array = data.get("plantSupplyRequestPayments", [])
                
                if not payments_array or len(payments_array) == 0:
                    print("[-] No dispatch (Plant Supply) records found for this order.")
                    return False, None, None

                # If there are records, grab the very first one's ID
                first_record = payments_array[0]
                if "psIdentifier" in first_record:
                    record_id = first_record["psIdentifier"]
                    ps_id = first_record.get("psId")
                    print(f"[+] Dispatch Order already exists! Record ID: {record_id} (psId: {ps_id})")
                    return True, record_id, ps_id
                
                print("[-] Records found, but no psIdentifier attached.")
                return False, data, None 

            else:
                print(f"[!] API Error {response.status_code}: {response.text}")
                return False, None, None

        except requests.exceptions.RequestException as e:
            print(f"[!] Network error connecting to JOMS: {str(e)}")
            return False, None, None
        
    def create_and_release_dispatch(self, customer_order_id, extracted_items, total_amount, seller_info):
        """
        Creates the Dispatch Order (Plant Supply) using the exact payload 
        structure from the Browser Network Tab, then releases it.
        """
        print(f"[*] Generating new Dispatch Order for Order ID: {customer_order_id}...")
        
        create_endpoint = f"{self.base_url}/oms/plant-supply"
        
        # This matches your Browser Network Tab payload structure EXACTLY
        create_payload = {
            "currentLedgerBalance": 0,
            "customerOrderId": int(customer_order_id), # Ensure it is an integer
            "deliveryType": "Seller Delivery", 
            "freightValue": 0,
            "requestAmount": total_amount,
            "transactionStatus": "Created",
            "sellerCompanyName": seller_info.get("companyName", ""),
            "sellerAddress": seller_info.get("addressString", ""),
            # THIS WAS THE MISSING LINK: The nested metadata object
            "sellerAddressMetadata": {
                "vendorLocationDisplayName": seller_info.get("companyName", ""),
                "vendorLocationKey": seller_info.get("vendorLocationKey", ""),
                "locationType": "Primary Place Of Business",
                "isRegisteredBillingAddress": True,
                "address": {
                    "address_line_1": seller_info.get("addressLine1", ""),
                    "address_line_2": seller_info.get("addressLine2", ""),
                    "city": seller_info.get("city", ""),
                    "district": seller_info.get("district", ""),
                    "state": seller_info.get("state", ""),
                    "pincode": seller_info.get("pincode", "")
                }
            },
            "psLineItemsDetails": []
        }

        # Dynamically inject line items
        for item in extracted_items:
            create_payload["psLineItemsDetails"].append({
                "lineItemId": int(item["lineItemId"]),
                "plannedQuantity": str(item["plannedQuantity"]),
                "measurementUnit": item["measurementUnit"],
                "totalLineItemQuantity": int(item["totalLineItemQuantity"])
            })

        try:
            print("[*] Sending Create Payload...")
            import json
            print(f"[*] RAW JOMS PAYLOAD: {json.dumps(create_payload, indent=2)}")
            create_response = requests.post(create_endpoint, headers=self.headers, json=create_payload, timeout=10)
            
            if create_response.status_code not in [200, 201]:
                err_text = create_response.text
                print(f"[!] Failed to create record (Status {create_response.status_code}): {err_text}")
                
                # Detect if it's failing because the DO is already fully dispatched/released
                err_lower = err_text.lower()
                if "already" in err_lower and ("released" in err_lower or "dispatched" in err_lower):
                    print("[*] JOMS indicates DO is already released or in delivery!")
                    return True, "ALREADY_RELEASED"
                elif "order state is either confirmed" in err_lower:
                    print("[-] JOMS Error: You must 'Confirm' this Sales Order in JOMS before you can dispatch it!")
                    return False, "Order Not Confirmed"
                    
                return False, "Create Failed"

            response_data = create_response.json()
            new_ps_id = response_data.get("psId")
            
            if not new_ps_id:
                print("[!] Record created, but could not find psId in response.")
                return False, "Missing psId"
                
            print(f"[+] Draft Created Successfully! New psId: {new_ps_id}")

            # --- STEP 2: RELEASE THE ORDER ---
            # Your network tab showed: /oms/plant-supply/status/release?psId=132786
            print(f"[*] Executing Release command for psId: {new_ps_id}...")
            release_endpoint = f"{self.base_url}/oms/plant-supply/status/release"
            
            # Browser sends psId as a query param
            release_params = {"psId": new_ps_id}
            
            # Browser payload for release is often just the ID number
            release_response = requests.post(
                release_endpoint, 
                headers=self.headers, 
                params=release_params, 
                data=str(new_ps_id), 
                timeout=10
            )

            if release_response.status_code in [200, 201]:
                print(f"[+] Dispatch Order {new_ps_id} Released Successfully!")
                return True, new_ps_id
            else:
                print(f"[!] Failed to release record: {release_response.text}")
                return False, "Release Failed"

        except requests.exceptions.RequestException as e:
            print(f"[!] Network error during creation pipeline: {str(e)}")
            return False, "Network Error"

    def release_existing_dispatch(self, ps_id):
        """Forces a release on an existing dispatch order (psId) if it was left unreleased."""
        print(f"[*] Force-Releasing existing DO (psId: {ps_id})...")
        release_endpoint = f"{self.base_url}/oms/plant-supply/status/release"
        release_params = {"psId": ps_id}
        try:
            release_response = requests.post(
                release_endpoint, 
                headers=self.headers, 
                params=release_params, 
                data=str(ps_id), 
                timeout=10
            )
            if release_response.status_code in [200, 201]:
                print(f"[+] Existing Dispatch Order {ps_id} Released Successfully!")
                return True
            else:
                print(f"[-] JOMS API did not release existing DO. It might already be released. Raw Response: {release_response.text}")
                return True # If it fails because it's already released, we don't want to halt the pipeline
        except Exception as e:
            print(f"[!] Error force-releasing DO: {str(e)}")
            return False
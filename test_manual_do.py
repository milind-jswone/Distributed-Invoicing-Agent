import os
import json
from dotenv import load_dotenv
from erp import JomsDispatchManager

load_dotenv()
token = os.getenv("JOMS_TOKEN")
joms = JomsDispatchManager(auth_token=token)

order_num = "JOO-E7BZZV94T"

print(f"[*] Fetching line items for {order_num}...")
line_item_data = joms.get_order_line_items(order_num)

if not line_item_data or "plantSupplyOrderLineItemsDTO" not in line_item_data:
    print("[!] Failed to get line items!")
    exit(1)

# Get customer order ID
customer_order_id = joms.get_real_customer_order_id(order_num)
if not customer_order_id:
    customer_order_id = line_item_data.get("customerOrderId") or line_item_data.get("orderId")
    if not customer_order_id:
        customer_order_id = line_item_data["plantSupplyOrderLineItemsDTO"][0].get("sellerOrderId")

print(f"[*] Customer Order ID: {customer_order_id}")

seller_info = line_item_data.get("sellerInfo", {})

# Build extracted items automatically from whatever is pending
extracted_items = []
total_amount = 0

for item in line_item_data["plantSupplyOrderLineItemsDTO"]:
    item_id = item.get("lineItemId")
    # Take pending quantity or ordered quantity
    qty = item.get("orderedQuantity")
    
    # Calculate amount
    price = item.get("pricePerUnit", 0)
    total_amount += (price * qty)
    
    extracted_items.append({
        "lineItemId": item_id,
        "plannedQuantity": str(qty),
        "measurementUnit": item.get("uom", "MT"),
        "totalLineItemQuantity": int(qty)
    })

print(f"[*] Dispatching {len(extracted_items)} items for total amount: {total_amount}")

success, result = joms.create_and_release_dispatch(
    customer_order_id=customer_order_id,
    extracted_items=extracted_items,
    total_amount=total_amount,
    seller_info=seller_info
)

if success:
    print(f"\n[+] BOOM! Successfully created and released DO manually via API: {result}")
else:
    print(f"\n[-] Failed to create DO via API. Reason: {result}")

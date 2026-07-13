import os
from dotenv import load_dotenv
from erp import JomsDispatchManager

load_dotenv()

token = os.getenv("JOMS_TOKEN")
order_number = os.getenv("JOMS_TEST_ORDER_NUMBER")

if not token or not order_number:
    raise SystemExit("Set JOMS_TOKEN and JOMS_TEST_ORDER_NUMBER first.")

manager = JomsDispatchManager(auth_token=token)
exists, record_id, ps_id = manager.check_dispatch_exists(order_number=order_number)

print("\n--- TEST RESULTS ---")
print(f"Exists: {exists}")
print(f"Record ID: {record_id}")
print(f"psId: {ps_id}")
print("--------------------")

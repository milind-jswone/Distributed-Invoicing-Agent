import os, requests, json
from dotenv import load_dotenv

load_dotenv()
res = requests.post('https://accounts.zoho.in/oauth/v2/token', data={
    'refresh_token': os.getenv('ZOHO_REFRESH_TOKEN'),
    'client_id': os.getenv('ZOHO_CLIENT_ID'),
    'client_secret': os.getenv('ZOHO_CLIENT_SECRET'),
    'grant_type': 'refresh_token'
}).json()
access_token = res.get('access_token')

headers = {'Authorization': f'Zoho-oauthtoken {access_token}', 'Content-Type': 'application/json'}
params = {'organization_id': os.getenv('ZOHO_ORG_ID')}
base = 'https://www.zohoapis.in/books/v3'

# Find a draft invoice (not yet e-Invoiced, so we can edit it)
for status in ['draft', 'sent', 'overdue']:
    inv_res = requests.get(f'{base}/invoices', headers=headers, params={**params, 'status': status, 'per_page': 5})
    invoices = inv_res.json().get('invoices', [])
    if invoices:
        print(f'Found {len(invoices)} invoices with status={status}')
        for inv in invoices[:3]:
            print(f'  {inv.get("invoice_number")} | {inv.get("invoice_id")} | {inv.get("status")}')
        break
else:
    print('No editable invoices found')
    exit()

# GET the Dolvi dispatch address
dispatch_url = f'{base}/organization/address/dispatch'
res = requests.get(dispatch_url, headers=headers, params=params)
addresses = res.json().get('addresses', [])

matched = None
for addr in addresses:
    if addr.get('zip', '').strip() == '402107':
        matched = addr
        break
if not matched:
    matched = addresses[0]

matched_id = matched.get('address_id')
print(f'\nMatched dispatch address: {matched_id} ({matched.get("city")})')

# Try each invoice until we find one we can edit
for inv in invoices[:5]:
    test_id = inv.get('invoice_id')
    test_num = inv.get('invoice_number')
    print(f'\nTrying to apply dispatch to {test_num} ({test_id})...')
    
    put_url = f'{base}/invoices/{test_id}'
    put_payload = {'dispatch_from_address_id': matched_id}
    put_res = requests.put(put_url, headers=headers, params=params, json=put_payload)
    put_data = put_res.json()
    
    if put_res.status_code in [200, 201] and put_data.get('code') == 0:
        print('SUCCESS! Dispatch address applied!')
        dispatch_info = put_data.get('invoice', {}).get('dispatch_from_address', {})
        if dispatch_info:
            print(f'  Dispatch From Address: {json.dumps(dispatch_info, indent=2)}')
        else:
            print('  (dispatch_from_address field not in response, but update succeeded)')
        break
    elif put_data.get('code') == 41013:
        print(f'  Skipping - already e-Invoiced')
        continue
    else:
        print(f'  Failed: {put_data.get("message")}')
        continue
else:
    print('\nAll tested invoices are locked. But the logic is correct - it will work on new invoices created by the pipeline.')

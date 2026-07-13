import fitz  # PyMuPDF
import requests
import json

class InvoiceExtractionEngine:
    def __init__(self, api_key: str, gateway_url: str):
        self.api_key = api_key
        self.gateway_url = gateway_url
        self.model_name = "gemini-2.5-flash" # Adjust if your gateway prefers a different model string

    def _extract_text_from_pdf(self, file_path: str) -> str:
        """Reads a digital PDF and returns the raw text."""
        try:
            doc = fitz.open(file_path)
            text = "".join([page.get_text() for page in doc])
            
            # HARD LIMIT: Prevent massive PDFs (or embedded garbage) from blowing up the 
            # LLM context window, which leaves 0 tokens for the actual JSON response.
            if len(text) > 15000:
                print(f"[!] Warning: PDF text is huge ({len(text)} chars). Truncating to save LLM context.")
                text = text[:15000]
                
            return text
        except Exception as e:
            print(f"Error reading {file_path}: {e}")
            return ""

    def _call_jsw_gateway(self, flat_prompt: str) -> str:
        """Handles the strict text-in/text-out connection to the JSW Enterprise Gateway."""
        headers = {
            "x-api-key": self.api_key,
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model_name,
            "prompt": flat_prompt,
            "stream": False,
            "stream_mode": "passthrough",
            "attachments": [],
            "max_tokens": 4096,
            "temperature": 0.1, 
            "web_search": False
        }
        
        response = requests.post(self.gateway_url, headers=headers, json=payload)
        response.raise_for_status()
        
        data = response.json()
        return data.get("text", "")

    def process_documents(self, invoice_path: str, eway_path: str = None) -> dict:
        """Main pipeline: Reads PDFs, builds the strict prompt, and parses the JSON."""
        
        invoice_text = self._extract_text_from_pdf(invoice_path)
        eway_text = self._extract_text_from_pdf(eway_path) if eway_path else "No E-way bill provided."

        system_instruction = """
        You are a precise data extraction tool. Analyze the provided Seller Invoice and E-way Bill text.
        Extract the required data and return it as a single, valid JSON object.
        Do not include any introductory or concluding text. Do not wrap the response in markdown code blocks. 
        Return ONLY the raw JSON matching this exact schema:
        {
            "bill_number": "string",
            "vehicle_number": "string or null",
            "bill_date": "string in YYYY-MM-DD format",
            "total_invoice_amount": float, 
            "skus": [
                {"item_name": "string", "quantity": float, "rate": float, "hsn_code": "string or null"}
            ],
            "seller_name": "string",
            "seller_address": "string",
            "seller_city": "string or null",
            "seller_state": "string or null",
            "seller_district": "string or null",
            "seller_pincode": "integer or null",
            "hsn_code": "string or null"
        }
        """

        flat_prompt = f"{system_instruction}\n\nSeller Invoice Text:\n{invoice_text}\n\nE-way Bill Text:\n{eway_text}"
        
        raw_llm_output = self._call_jsw_gateway(flat_prompt)
        
        # Clean up potential markdown wrappers
        cleaned = raw_llm_output.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned.split("```")[1].split("```")[0].strip()
            
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as e:
            print("Failed to parse LLM output. Raw output was:", raw_llm_output)
            raise e

# --- Execution Example ---
if __name__ == "__main__":
    import os
    from dotenv import load_dotenv

    load_dotenv()

    # Initialize the engine with your corporate credentials
    extractor = InvoiceExtractionEngine(
        api_key=os.getenv("LLM_API_KEY"),
        gateway_url=os.getenv("LLM_GATEWAY_URL", "https://llm-playground.jswone.in/api/invoke")
    )
    
    # Pass the local files
    extracted_data = extractor.process_documents(invoice_path="MH44U7295.pdf"
       # ,eway_path="eway_sample.pdf"
       )
    
    print("Success! Extracted Data:")
    print(json.dumps(extracted_data, indent=4))

import csv
import io
import base64
import json
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from openai import OpenAI

from hsms.const import OPEN_API_KEY
from pdf2image import convert_from_bytes

client = OpenAI(api_key=OPEN_API_KEY)  # use env var in production


def upload_page(request):
    return render(request, "upload_id.html")


@csrf_exempt
def process_images(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST method required"}, status=405)

    files = request.FILES.getlist("images")
    if not files:
        return JsonResponse({"error": "No images uploaded"}, status=400)

    images_data = []
    for f in files:
        content_type = f.content_type.lower()
        if content_type.startswith("image/"):
            b64 = base64.b64encode(f.read()).decode("utf-8")
            images_data.append({
                "type": "image_url",
                "image_url": {"url": f"data:{content_type};base64,{b64}"}
            })
        elif content_type == "application/pdf":
            # Convert PDF pages to images (JPEG) using pdf2image
            pdf_bytes = f.read()
            try:
                images = convert_from_bytes(pdf_bytes)
                for img in images:
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG")
                    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
                    images_data.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
                    })
            except Exception as e:
                return JsonResponse({"error": f"Failed to process PDF: {str(e)}"}, status=400)
        else:
            return JsonResponse({"error": f"Unsupported file type: {content_type}"}, status=400)

    prompt = (
        'You are processing MULTIPLE passport/ID documents uploaded by a user.\n'
        'CRITICAL INSTRUCTIONS:\n'
        '1. You will receive between 1-8 document images\n'
        '2. Extract data from EVERY document you see\n'
        '3. Return a JSON array with ONE object per person/document\n'
        '4. If you see 3 passports, return 3 guest objects in the array\n'
        'EXTRACTION RULES:\n'
        '- Extract ONLY clearly visible, readable information\n'
        '- Use null for any unclear or missing fields\n'
        '- Do NOT guess or infer data\n'
        '- Cross-validate with MRZ (Machine Readable Zone) if present\n'
        '- Dates MUST be DD-MM-YYYY format\n'
        '-Extract ONLY information that is CLEARLY VISIBLE and READABLE in the image\n'
        '-If text is blurry, unclear, or not present - return null for that field\n'
        '- Do NOT guess, infer, or make assumptions about missing data\n'
        '- Do NOT fill in fields based on similar documents you\'ve seen\n'
        '- Cross-validate data between the visual text and Machine Readable Zone (MRZ) if present\n'
        'REQUIRED OUTPUT FORMAT:\n'
        'Return ONLY a valid JSON array. No explanations, no markdown formatting, no text before or after.\n'
        'REQUIRED FIELDS (exact names):\n'
        '{\n'
        '  "firstName": "string",\n'
        '  "lastName": "string",\n'
        '  "nationality": "full country name",\n'
        '  "gender": "M or F",\n'
        '  "birthDate": "DD-MM-YYYY",\n'
        '  "placeOfBirth": "string or null",\n'
        '  "documentType": "Passport/Emirates ID/National ID",\n'
        '  "documentNumber": "string",\n'
        '  "issueCountry": "string",\n'
        '  "issueDate": "DD-MM-YYYY",\n'
        '  "expiryDate": "DD-MM-YYYY",\n'
        '  "phoneUAE": null,\n'
        '  "phoneHome": null,\n'
        '  "email": null,\n'
        '  "visitPurpose": null,\n'
        '  "mainGuest": true,\n'
        '  "accessibility": "none"\n'
        '}\n'
        'OUTPUT FORMAT:\n'
        'Return ONLY a valid JSON array. No markdown, no explanations.\n'
        'Example for 2 documents:\n'
        '[\n'
        '  {\n'
        '    "firstName": "John",\n'
        '    "lastName": "Smith",\n'
        '    "nationality": "United States of America",\n'
        '    "gender": "M",\n'
        '    "birthDate": "15-03-1985",\n'
        '    ...\n'
        '  },\n'
        '  {\n'
        '    "firstName": "Jane",\n'
        '    "lastName": "Doe",\n'
        '    "nationality": "United Kingdom",\n'
        '    "gender": "F",\n'
        '    "birthDate": "22-07-1990",\n'
        '    ...\n'
        '  }\n'
        ']\n'
        'CRITICAL: Process ALL documents in the batch. Do not skip any.\n'
        'MACHINE READABLE ZONE (MRZ):\n'
        'If the document has a MRZ (two lines of text at bottom with <<< symbols): - Use MRZ to verify: documentNumber, birthDate, expiryDate, gender - MRZ format: PNCOUNTRY<<\n'
        'DATA VALIDATION:\n'
        '- Names: Only extract if clearly readable (capitalized properly)\n'
        '- Dates: MUST be in DD-MM-YYYY format (e.g., 15-03-1990)\n'
        '- Dates: birthDate must be in the past, expiryDate in the future\n'
        '- Gender: Convert "Male" to "M", "Female" to "F"\n'
        '- Nationality/Country: Use full official name (e.g., "United States of America" not "USA")\n'
        '- Document Number: Extract exactly as shown, including any letters/numbers'
    )

    completion = client.chat.completions.create(
        model="gpt-4o-mini",  # or "gpt-4o" for best OCR
        messages=[
            {"role": "system", "content": "You are an OCR data extraction assistant."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    *images_data
                ]
            }
        ]
    )

    raw_response = completion.choices[0].message.content
    raw_response = raw_response.replace("\n", "").replace("```json", "").replace("```", "")
    try:
        data = json.loads(raw_response)
    except json.JSONDecodeError:
        return JsonResponse({
            "error": "Failed to parse GPT response",
            "raw_response": raw_response
        })

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["firstName",
        "lastName",
        "nationality",
        "gender",
        "birthDate",
        "placeOfBirth",
        "documentType",
        "documentNumber",
        "issueCountry",
        "issueDate",
        "expiryDate",
        "phoneUAE",
        "phoneHome",
        "email",
        "visitPurpose",
        "mainGuest",
        "accessibility"])
    writer.writeheader()
    for entry in data:
        writer.writerow(entry)

    response = HttpResponse(output.getvalue(), content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="user_data.csv"'
    return response

import base64
import json
import os
from pathlib import Path
import requests

BUFFER_GQL = "https://api.buffer.com"
BUFFER_UPLOAD_URL = "https://uploads.buffer.com/uploads"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}",
        "Content-Type": "application/json",
    }


def get_organization_id() -> str:
    query = """
    query {
      account {
        organizations {
          id
          name
        }
      }
    }
    """
    resp = requests.post(BUFFER_GQL, headers=_headers(), json={"query": query}, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if data.get("errors"):
        raise RuntimeError(f"Buffer org lookup failed: {data['errors']}")
    orgs = (data.get("data") or {}).get("account", {}).get("organizations", [])
    if not orgs:
        raise RuntimeError("No Buffer organization found for this API key.")
    return orgs[0]["id"]


def list_buffer_channels():
    """Prints your Buffer organization and connected channel IDs."""
    org_id = get_organization_id()
    ch_query = """
    query GetChannels($input: ChannelsInput!) {
      channels(input: $input) {
        id
        name
        service
      }
    }
    """
    resp = requests.post(
        BUFFER_GQL,
        headers=_headers(),
        json={"query": ch_query, "variables": {"input": {"organizationId": org_id}}},
        timeout=30,
    )
    print("Organization ID:", org_id)
    print("Channels status:", resp.status_code)
    print(json.dumps(resp.json(), indent=2))


def upload_chart_file(chart_rel_path: str) -> str:
    """Uploads the local PNG directly to Buffer and returns its asset ID."""
    file_path = Path(chart_rel_path)
    if not file_path.exists():
        raise FileNotFoundError(f"Chart file not found: {file_path}")

    file_bytes = file_path.read_bytes()
    org_id = get_organization_id()

    fn_b64 = base64.b64encode(file_path.name.encode("utf-8")).decode("ascii")
    org_b64 = base64.b64encode(org_id.encode("utf-8")).decode("ascii")

    upload_headers = {
        "Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}",
        "Tus-Resumable": "1.0.0",
        "Content-Type": "application/offset+octet-stream",
        "Upload-Length": str(len(file_bytes)),
        "Upload-Metadata": f"filename {fn_b64},organizationId {org_b64}",
    }

    resp = requests.post(
        BUFFER_UPLOAD_URL,
        headers=upload_headers,
        data=file_bytes,
        timeout=45,
    )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Buffer upload failed ({resp.status_code}): {resp.text}")

    try:
        payload = resp.json()
    except ValueError:
        raise RuntimeError(
            f"Buffer upload returned non-JSON ({resp.status_code}). "
            f"Location={resp.headers.get('Location')} Body={resp.text[:300]}"
        )

    asset_id = payload.get("id")
    if not asset_id:
        raise RuntimeError(f"Buffer upload returned no asset ID: {payload}")
    return asset_id


def format_post_text(signal: dict) -> str:
    ldh = signal["listing_high"]
    pct = ((signal["close"] - ldh) / ldh) * 100
    seg_clean = signal["segment"].replace("_", " ")
    seg_tag = f"#{signal['segment'].replace('_', '')}"
    short_name = signal["company_name"][:32].strip()

    return (
        f"🚨 IPO Listing Day High Breakout\n\n"
        f"${signal['symbol']} ({short_name})\n"
        f"Segment: {seg_clean}\n"
        f"Listed: {signal['listing_date']} | LDH: ₹{ldh:,.2f}\n"
        f"Close: ₹{signal['close']:,.2f} (+{pct:.2f}% above LDH)\n\n"
        f"{seg_tag} #IPO #IndianStockMarket\n"
        f"Data alert only. Not financial advice."
    )


def post_via_buffer(signal: dict, chart_rel_path: str) -> str:
    asset_id = upload_chart_file(chart_rel_path)
    text = format_post_text(signal)

    mutation = """
    mutation CreateBreakoutPost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id status } }
        ... on MutationError { message }
      }
    }
    """
    variables = {
        "input": {
            "channelId": os.environ["BUFFER_CHANNEL_ID"],
            "text": text,
            "schedulingType": "automatic",
            "mode": "shareNow",
            "assets": [{"image": {"id": asset_id}}],
        }
    }

    resp = requests.post(
        BUFFER_GQL,
        headers=_headers(),
        json={"query": mutation, "variables": variables},
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Buffer createPost HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    if data.get("errors"):
        raise RuntimeError(f"Buffer GraphQL error: {data['errors']}")

    result = (data.get("data") or {}).get("createPost") or {}
    if "message" in result:
        raise RuntimeError(f"Buffer mutation error: {result['message']}")
    if "post" not in result:
        raise RuntimeError(f"Unexpected Buffer response: {data}")

    return result["post"]["id"]

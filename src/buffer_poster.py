import json
import os
import time
import requests

BUFFER_GQL = "https://api.buffer.com"
BUFFER_UPLOAD_URL = "https://uploads.buffer.com/uploads/url"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}",
        "Content-Type": "application/json",
    }


def list_buffer_channels():
    """Fetches your organization ID first, then queries channels at the top level."""
    org_query = """
    query {
      account {
        organizations {
          id
          name
        }
      }
    }
    """
    org_resp = requests.post(BUFFER_GQL, headers=_headers(), json={"query": org_query}, timeout=30)
    org_data = org_resp.json()
    print("Organizations response:", json.dumps(org_data, indent=2))

    orgs = org_data.get("data", {}).get("account", {}).get("organizations", [])
    if not orgs:
        print("No organizations found. Double-check your BUFFER_API_KEY.")
        return

    org_id = orgs[0]["id"]
    ch_query = """
    query GetChannels($input: ChannelsInput!) {
      channels(input: $input) {
        id
        name
        service
      }
    }
    """
    ch_resp = requests.post(
        BUFFER_GQL,
        headers=_headers(),
        json={"query": ch_query, "variables": {"input": {"organizationId": org_id}}},
        timeout=30,
    )
    print("Channels status:", ch_resp.status_code)
    print(json.dumps(ch_resp.json(), indent=2))


def wait_for_image_url(url: str, retries: int = 8):
    """Waits a few seconds until GitHub's raw chart link is live for Buffer to fetch."""
    for _ in range(retries):
        r = requests.head(url, timeout=15)
        if r.status_code == 200:
            return
        time.sleep(3)
    raise RuntimeError(f"Chart URL not reachable yet: {url}")


def upload_chart_from_url(public_chart_url: str, filename: str) -> str:
    wait_for_image_url(public_chart_url)
    resp = requests.post(
        BUFFER_UPLOAD_URL,
        headers={**_headers(), "Prefer": "wait=30"},
        json={"url": public_chart_url, "metadata": {"name": filename}},
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json()["id"]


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
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    raw_url = f"https://raw.githubusercontent.com/{repo}/{branch}/{chart_rel_path}"

    asset_id = upload_chart_from_url(raw_url, chart_rel_path.split("/")[-1])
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
    resp.raise_for_status()
    data = resp.json()
    result = data.get("data", {}).get("createPost", {})
    if "message" in result:
        raise RuntimeError(f"Buffer error: {result['message']}")
    return result["post"]["id"]

from azure.search.documents import SearchClient
from azure.core.credentials import AzureKeyCredential
from typing import List, Optional
import os
from kv_config import require_secret
import logging
from dotenv import load_dotenv

# Load environment variables (idempotent)
load_dotenv(".env")

# (Optional structure example retained for reference; not used in current logic)
# class SummaryResponse(TypedDict):
#     Summary: str
#     KeyPoints: List[str]
#     Items: List[Dict[str, Any]]


def _load_env_connection() -> tuple[str, str, str, str]:
    """Return (endpoint, document_index, policy_index, key) from environment variables.

    Required env vars:
      SEARCH_ENDPOINT
      SEARCH_DOCUMENT_INDEX
      SEARCH_POLICY_INDEX
      SEARCH_API_KEY
    """
    endpoint = require_secret("SEARCH_ENDPOINT")
    doc_index = require_secret("SEARCH_DOCUMENT_INDEX")
    policy_index = require_secret("SEARCH_POLICY_INDEX")
    key = require_secret("SEARCH_API_KEY")
    missing = [n for n, v in [
        ("SEARCH_ENDPOINT", endpoint),
        ("SEARCH_DOCUMENT_INDEX", doc_index),
        ("SEARCH_POLICY_INDEX", policy_index),
        ("SEARCH_API_KEY", key),
    ] if not v]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
    return endpoint, doc_index, policy_index, key


def summary_tool(filename: str) -> List[dict]:
    endpoint, document_index, policy_index, key = _load_env_connection()

    search_client = SearchClient(endpoint, document_index, AzureKeyCredential(key))
    results = search_client.search(
        search_text="*",
        filter=f"filename eq '{filename}'",
        order_by=["ParagraphId"],
    )

    out_list = []
    for result in results:
        entry = {
            "title": result.get("title"),
            "summary": result.get("summary"),
            "keyphrases": result.get("keyphrases", []),
            "isCompliant": result.get("isCompliant", True),
            "CompliantCollection": result.get("CompliantCollection", []),
            "NonCompliantCollection": result.get("NonCompliantCollection", []),
        }

        if not entry["isCompliant"]:
            policylist = []
            for policyid in entry["NonCompliantCollection"]:
                policy = get_policyinfo(policyid, endpoint, policy_index, key)
                if policy is None:
                    logging.warning(f"No policy info found for ID {policyid}")
                    continue
                policylist.append(policy)
            entry["NonCompliantPolicies"] = policylist

        out_list.append(entry)

    return out_list


def get_policyinfo(policyid: int, endpoint: str, policy_index: str, key: str) -> Optional[dict]:

    search_client = SearchClient(endpoint, policy_index, AzureKeyCredential(key))
    results = search_client.search(
        filter=f"PolicyId eq '{policyid}'",
        select="id,title,instruction,tags,severity"
    )

    results_list = [r for r in results]
    if not results_list:
        return None
    # convert the first result (SearchDocument) into a plain dict
    return dict(results_list[0])

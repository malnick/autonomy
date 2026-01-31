"""1Password Connect client to resolve op:// references and fetch item secrets.

Use with 1Password Connect Server (https://developer.1password.com/docs/connect/)
so the SRE diagnosis runtime can retrieve credentials without pausing for manual approval.

Environment:
  OP_CONNECT_HOST: Connect server URL (e.g. https://connect.example.com)
  OP_CONNECT_TOKEN: Connect API token (from Secrets Automation workflow)
"""

import os
import re
import urllib.parse

try:
  import requests
except ImportError:
  requests = None

# op://vault/item or op://vault/item/section/field
OP_REF_PATTERN = re.compile(
  r"op://([^/\s]+)/([^/\s]+)(?:/([^/\s]+)/([^/\s]+))?"
)


def _connect_available():
  """Return True if Connect host and token are set."""
  return bool(
    requests
    and os.environ.get("OP_CONNECT_HOST")
    and os.environ.get("OP_CONNECT_TOKEN")
  )


def _api():
  """Return (base_url, headers) for Connect API, or (None, None) if not configured."""
  host = (os.environ.get("OP_CONNECT_HOST") or "").rstrip("/")
  token = os.environ.get("OP_CONNECT_TOKEN")
  if not host or not token:
    return None, None
  return f"{host}/v1", {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _get_vault_uuid_by_name(base_url, headers, vault_name):
  """Resolve vault name to UUID via Connect API."""
  filter_val = urllib.parse.quote(f'name eq "{vault_name}"')
  r = requests.get(f"{base_url}/vaults", params={"filter": filter_val}, headers=headers, timeout=10)
  r.raise_for_status()
  vaults = r.json()
  if not vaults:
    raise ValueError(f"Vault not found: {vault_name}")
  return vaults[0]["id"]


def _get_item_uuid_by_title(base_url, headers, vault_uuid, item_title):
  """Resolve item title to UUID within a vault."""
  filter_val = urllib.parse.quote(f'title eq "{item_title}"')
  r = requests.get(
    f"{base_url}/vaults/{vault_uuid}/items",
    params={"filter": filter_val},
    headers=headers,
    timeout=10,
  )
  r.raise_for_status()
  items = r.json()
  if not items:
    raise ValueError(f"Item not found: {item_title} in vault {vault_uuid}")
  return items[0]["id"]


def _item_to_fields_map(item):
  """Build a flat map of field label (or purpose) -> value for an item."""
  result = {}
  for field in item.get("fields") or []:
    label = field.get("label") or field.get("purpose") or field.get("id")
    if label and "value" in field:
      result[label] = field["value"]
  # Standard purposes for login/database items
  for field in item.get("fields") or []:
    purpose = field.get("purpose")
    if purpose and purpose in ("USERNAME", "PASSWORD", "NOTES") and "value" in field:
      result[purpose.lower()] = field["value"]
  return result


def get_item_by_op_ref(op_ref):
  """
  Resolve an op:// reference and return the item's secret fields as a dict.

  Supports:
    op://vault_name/item_title
    op://vault_name/item_title/section_label/field_label

  Args:
    op_ref: Reference string (e.g. op://Infrastructure/prod-db).

  Returns:
    Dict mapping field labels/purposes to values (e.g. {"password": "...", "username": "..."}).

  Raises:
    ValueError: If Connect is not configured, op_ref is invalid, or item not found.
  """
  if not requests:
    raise ValueError("requests is required for 1Password Connect; add it to requirements")
  base_url, headers = _api()
  if not base_url:
    raise ValueError("OP_CONNECT_HOST and OP_CONNECT_TOKEN must be set")
  m = OP_REF_PATTERN.match(op_ref.strip())
  if not m:
    raise ValueError(f"Invalid op:// reference: {op_ref}")
  vault_name, item_title, section_label, field_label = m.groups()
  vault_uuid = _get_vault_uuid_by_name(base_url, headers, vault_name)
  item_uuid = _get_item_uuid_by_title(base_url, headers, vault_uuid, item_title)
  r = requests.get(
    f"{base_url}/vaults/{vault_uuid}/items/{item_uuid}",
    headers=headers,
    timeout=10,
  )
  r.raise_for_status()
  item = r.json()
  fields = _item_to_fields_map(item)
  if section_label and field_label:
    # Request for a specific section/field - try to match; Connect API uses UUIDs for sections
    for f in item.get("fields") or []:
      if f.get("label") == field_label:
        if "value" in f:
          return {field_label: f["value"]}
    if field_label in fields:
      return {field_label: fields[field_label]}
    raise ValueError(f"Field not found: {field_label} in item {item_title}")
  return fields


def extract_op_refs_from_text(text):
  """Extract all op:// references from a block of text."""
  if not text:
    return []
  refs = set()
  for m in OP_REF_PATTERN.finditer(text):
    refs.add(m.group(0))
  return list(refs)


def connect_available():
  """Return True if 1Password Connect is configured and usable."""
  if not _connect_available():
    return False
  try:
    host = (os.environ.get("OP_CONNECT_HOST") or "").rstrip("/")
    if not host:
      return False
    headers = {"Authorization": f"Bearer {os.environ.get('OP_CONNECT_TOKEN')}"}
    r = requests.get(f"{host}/heartbeat", headers=headers, timeout=5)
    return r.status_code == 200
  except Exception:
    return False

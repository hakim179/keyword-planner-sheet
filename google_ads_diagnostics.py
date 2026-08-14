"""Turn Google Ads exceptions into safe, actionable diagnostics."""

import re


DIAGNOSTICS = {
    "transient": (
        "Google Ads had a temporary timeout or service interruption.",
        "The application will retry automatically. Try again later if all retries fail.",
        False,
    ),
    "authorization_expired": (
        "Your Google Ads authorization expired or is invalid.",
        "Click Reconnect Google Ads Account and authorize again.",
        True,
    ),
    "oauth_client": (
        "OAuth Client ID or Client Secret may be incorrect.",
        "Go back to Google Ads Setup and check Client ID and Client Secret from Google Cloud.",
        True,
    ),
    "developer_token": (
        "Your Google Ads Developer Token is not approved or not allowed for this account.",
        "Open Google Ads API Center and check the Developer Token approval status.",
        False,
    ),
    "permission": (
        "Google Ads authorization is connected, but Keyword Planner access is denied for the selected Customer ID.",
        "Check the OAuth user's access to the selected Google Ads account.",
        True,
    ),
    "customer_id": (
        "Customer ID may be wrong or not accessible.",
        "Check Customer ID. Write it without dashes. If using a Manager Account, add Login Customer ID.",
        False,
    ),
    "login_customer_id": (
        "Login Customer ID may be required.",
        "Enter the Manager Account ID in Login Customer ID without dashes.",
        False,
    ),
    "quota": (
        "Google Ads API quota or rate limit was reached.",
        "Wait and try again later.",
        False,
    ),
    "config": (
        "Google Ads configuration is incomplete.",
        "Go back to Google Ads Setup and fill all required fields.",
        False,
    ),
    "unknown": (
        "Google Ads could not complete the connection test.",
        "Show diagnostics, check the setup values, and try again.",
        False,
    ),
}

FALLBACK_CODES = {
    "authorization_expired": ("INVALID_GRANT", "OAUTH_TOKEN_INVALID"),
    "oauth_client": ("INVALID_CLIENT", "UNAUTHORIZED_CLIENT"),
    "developer_token": ("DEVELOPER_TOKEN_NOT_APPROVED", "DEVELOPER_TOKEN_PROHIBITED"),
    "permission": ("USER_PERMISSION_DENIED", "PERMISSION_DENIED"),
    "customer_id": ("CUSTOMER_NOT_FOUND", "INVALID_CUSTOMER", "CUSTOMER_NOT_ENABLED"),
    "login_customer_id": ("LOGIN_CUSTOMER_ID_PARAMETER_MISSING",),
    "quota": ("RESOURCE_EXHAUSTED", "RATE_LIMIT"),
    "config": ("CONFIG_MISSING",),
}


def _safe_token(value, limit=100):
    """Keep only characters suitable for a short code or request identifier."""
    match = re.search(r"[A-Za-z0-9_.:-]+", str(value or ""))
    return match.group(0)[:limit] if match else ""


def _google_ads_error_codes(error):
    codes = []
    failure = getattr(error, "failure", None)
    for item in getattr(failure, "errors", ()) or ():
        error_code = getattr(item, "error_code", None)
        if error_code is None:
            continue
        try:
            field_name = error_code.WhichOneof("error_code")
        except Exception:
            try:
                field_name = error_code._pb.WhichOneof("error_code")
            except Exception:
                field_name = ""
        value = getattr(error_code, field_name, "") if field_name else ""
        value_name = getattr(value, "name", value)
        code = ":".join(part for part in (_safe_token(field_name), _safe_token(value_name)) if part)
        if code and code not in codes:
            codes.append(code)
    return codes


def _classification_text(error, codes):
    """Build matching text only; it is never returned to the UI or a logger."""
    parts = [type(error).__name__, *codes]
    try:
        parts.append(str(error))
    except Exception:
        pass
    return " ".join(parts).lower()


def classify_google_ads_error(error, stage=None):
    """Return a diagnostic containing only allow-listed, non-secret fields."""
    codes = _google_ads_error_codes(error)
    text = _classification_text(error, codes)

    rules = (
        ("transient", ("deadline_exceeded", "service_unavailable", "temporarily unavailable", "connection reset", "internal_error")),
        ("config", ("filenotfounderror", "missingoauthclientcredentials", "config_missing", "required field")),
        ("authorization_expired", ("invalid_grant", "refresherror", "oauth_token_invalid", "token has been expired", "token has been revoked")),
        ("oauth_client", ("invalid_client", "unauthorized_client", "client authentication failed")),
        ("developer_token", ("developer_token", "developer token", "developer_token_prohibited", "developer_token_not_approved")),
        ("permission", ("permission_denied", "user_permission_denied", "authorization_error", "does not have permission", "access denied")),
        ("login_customer_id", (
            "invalid_login_customer_id",
            "login_customer_id_parameter_invalid",
            "login customer id is invalid",
            "login customer id must contain exactly 10 digits",
            "malformed customers/",
        )),
        ("customer_id", ("customer_not_found", "customer not found", "invalid_customer", "customer_not_enabled", "customer not accessible")),
        ("quota", ("quota", "rate_limit", "rate limit", "resource_exhausted", "too many requests")),
    )
    category = next((name for name, markers in rules if any(marker in text for marker in markers)), "unknown")
    reason, fix, oauth_related = DIAGNOSTICS[category]
    if not codes:
        codes = [
            code
            for code in FALLBACK_CODES.get(category, ())
            if code.lower() in text
        ][:1]

    request_id = _safe_token(getattr(error, "request_id", ""))
    if not request_id:
        match = re.search(r"request[_ -]?id[^A-Za-z0-9]+([A-Za-z0-9_.:-]+)", text, re.IGNORECASE)
        request_id = _safe_token(match.group(1)) if match else ""

    return {
        "category": category,
        "reason": reason,
        "fix": fix,
        "code": ", ".join(codes[:3]),
        "request_id": request_id,
        "oauth_related": oauth_related,
        "stage": _safe_stage(stage),
    }


def format_runtime_google_ads_diagnostic(
    error,
    workflow,
    customer_id,
    login_customer_id,
    config_source,
):
    """Format an allow-listed runtime diagnostic without credential values."""
    allowed_workflows = {"Fill Search Volume", "Generate Keyword Ideas"}
    safe_workflow = workflow if workflow in allowed_workflows else "Google Ads workflow"
    diagnostic = classify_google_ads_error(error, stage="Keyword Planner request")

    def safe_id(value):
        text = str(value or "").strip()
        if text.lower().startswith("customers/"):
            text = text[len("customers/"):]
        digits = re.sub(r"[-\s]", "", text)
        return digits if digits.isdigit() and len(digits) == 10 else "Not configured or invalid"

    allowed_sources = {"AppData", "Local development fallback", "Project google-ads.yaml"}
    safe_source = config_source if config_source in allowed_sources else "Not available"
    lines = [
        f"Failed workflow: {safe_workflow}",
        "Failed stage: Keyword Planner request",
        f"Error category: {diagnostic['category']}",
        f"Technical error code: {diagnostic['code'] or 'Not available'}",
        f"Google Ads request_id: {diagnostic['request_id'] or 'Not available'}",
        f"Current Customer ID: {safe_id(customer_id)}",
        f"Current Login Customer ID: {safe_id(login_customer_id)}",
        f"Active config source: {safe_source}",
        f"Message: {diagnostic['reason']}",
    ]
    if diagnostic["category"] == "permission":
        lines.extend([
            "Recommended fixes:",
            "- Check that the OAuth Google user has Admin or Standard access to the selected Google Ads account.",
            "- Check that the selected Customer ID is an active Google Ads account.",
            "- Open Keyword Planner manually inside Google Ads for this account.",
            "- Check that the Developer Token access level and permissible use allow KeywordPlanIdeaService / Keyword Planner.",
            "- If using a Manager Account, confirm Login Customer ID is the correct manager ID without dashes.",
        ])
    else:
        lines.append(f"Recommended fix: {diagnostic['fix']}")
    return "\n".join(lines)


def _safe_stage(stage):
    """Return only a known connection-test stage; never echo arbitrary input."""
    allowed = {
        "Config load",
        "OAuth authorization",
        "Accessible accounts",
        "Selected customer",
        "Keyword Planner request",
    }
    return stage if stage in allowed else "Not available"

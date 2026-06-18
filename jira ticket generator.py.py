import streamlit as st
import pandas as pd
import requests
import json
from requests.auth import HTTPBasicAuth

# ─── Page Config ────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Jira Ticket Generator",
    page_icon="🎫",
    layout="wide",
)

# ─── Styles ─────────────────────────────────────────────────────────────────
st.markdown("""
<style>
    .main { background-color: #0d1117; }
    section[data-testid="stSidebar"] { background-color: #161b22; border-right: 1px solid #30363d; }
    section[data-testid="stSidebar"] * { color: #c9d1d9 !important; }
    .stTextInput > div > div > input, .stTextInput > div > div > input:focus {
        background-color: #21262d; border: 1px solid #30363d; color: #c9d1d9; border-radius: 6px;
    }
    .stSelectbox > div > div { background-color: #21262d; border: 1px solid #30363d; color: #c9d1d9; border-radius: 6px; }
    .stDataFrame { border: 1px solid #30363d; border-radius: 8px; }
    .status-success { background: #1a3a2a; border: 1px solid #2ea043; border-radius: 6px; padding: 10px 14px; color: #3fb950; margin: 4px 0; }
    .status-error   { background: #3a1a1a; border: 1px solid #f85149; border-radius: 6px; padding: 10px 14px; color: #f85149; margin: 4px 0; }
    .status-skip    { background: #2a2a1a; border: 1px solid #d29922; border-radius: 6px; padding: 10px 14px; color: #e3b341; margin: 4px 0; }
    .pill {
        display: inline-block; background: #21262d; border: 1px solid #30363d;
        border-radius: 12px; padding: 2px 10px; font-size: 12px; color: #8b949e; margin: 2px;
    }
    h1, h2, h3 { color: #e6edf3 !important; }
    .stButton > button {
        background: #238636; color: #ffffff; border: 1px solid #2ea043;
        border-radius: 6px; font-weight: 600; padding: 8px 20px;
    }
    .stButton > button:hover { background: #2ea043; border-color: #3fb950; }
    .stButton > button[kind="secondary"] { background: #21262d; color: #c9d1d9; border: 1px solid #30363d; }
</style>
""", unsafe_allow_html=True)


# ─── Jira Helpers ────────────────────────────────────────────────────────────

def get_auth(email, token):
    return HTTPBasicAuth(email, token)

def test_connection(base_url, email, token):
    url = f"{base_url}/rest/api/3/myself"
    r = requests.get(url, auth=get_auth(email, token), timeout=10)
    return r.status_code == 200, r

def get_projects(base_url, email, token):
    url = f"{base_url}/rest/api/3/project"
    r = requests.get(url, auth=get_auth(email, token), timeout=10)
    if r.status_code == 200:
        return r.json()
    return []

def get_issue_types(base_url, email, token, project_key):
    url = f"{base_url}/rest/api/3/issue/createmeta?projectKeys={project_key}&expand=projects.issuetypes.fields"
    r = requests.get(url, auth=get_auth(email, token), timeout=10)
    if r.status_code == 200:
        data = r.json()
        projects = data.get("projects", [])
        if projects:
            return projects[0].get("issuetypes", [])
    return []

def get_custom_fields(base_url, email, token, project_key, issue_type_id):
    url = (
        f"{base_url}/rest/api/3/issue/createmeta"
        f"?projectKeys={project_key}&issuetypeIds={issue_type_id}&expand=projects.issuetypes.fields"
    )
    r = requests.get(url, auth=get_auth(email, token), timeout=10)
    if r.status_code == 200:
        data = r.json()
        projects = data.get("projects", [])
        if projects:
            issue_types = projects[0].get("issuetypes", [])
            if issue_types:
                return issue_types[0].get("fields", {})
    return {}

def create_issue(base_url, email, token, payload):
    url = f"{base_url}/rest/api/3/issue"
    r = requests.post(
        url,
        auth=get_auth(email, token),
        headers={"Content-Type": "application/json"},
        data=json.dumps(payload),
        timeout=15,
    )
    return r.status_code in (200, 201), r


# ─── Build Jira Field Payload ────────────────────────────────────────────────

def build_field_value(field_meta, raw_value):
    """Convert a CSV string value into the format Jira expects for a given field schema."""
    schema = field_meta.get("schema", {})
    field_type = schema.get("type", "string")
    custom_type = schema.get("custom", "")

    if raw_value is None or str(raw_value).strip() == "" or str(raw_value).lower() == "nan":
        return None

    val = str(raw_value).strip()

    # Text / paragraph fields
    if field_type == "string":
        return val

    # Number fields
    if field_type == "number":
        try:
            return float(val) if "." in val else int(val)
        except ValueError:
            return val

    # Option fields (single select like Priority, custom single-select)
    if field_type == "option" or "select" in custom_type.lower():
        return {"value": val}

    # Array of options (multi-select)
    if field_type == "array":
        items_type = schema.get("items", "string")
        values = [v.strip() for v in val.split(",")]
        if items_type == "option":
            return [{"value": v} for v in values if v]
        if items_type == "string":
            return values
        # Array of objects with name (e.g. components, fix versions)
        return [{"name": v} for v in values if v]

    # User fields
    if field_type == "user":
        return {"accountId": val}

    # Date fields
    if field_type == "date" or field_type == "datetime":
        return val

    # Fallback
    return val


def build_adf_description(text):
    """Wrap plain text in Atlassian Document Format for description fields."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": text}],
            }
        ],
    }


# ─── Session State Init ──────────────────────────────────────────────────────

for k, default in {
    "connected": False,
    "projects": [],
    "issue_types": [],
    "fields_meta": {},
    "results": [],
}.items():
    if k not in st.session_state:
        st.session_state[k] = default


# ─── Sidebar: Credentials ────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## 🔐 Jira Credentials")
    base_url = st.text_input("Jira Base URL", placeholder="https://yourorg.atlassian.net")
    email = st.text_input("Email", placeholder="you@company.com")
    api_token = st.text_input("API Token", type="password", placeholder="Your Jira API token")

    if st.button("Connect to Jira", use_container_width=True):
        if base_url and email and api_token:
            with st.spinner("Connecting…"):
                ok, resp = test_connection(base_url.rstrip("/"), email, api_token)
            if ok:
                st.session_state.connected = True
                st.session_state.projects = get_projects(base_url.rstrip("/"), email, api_token)
                st.success("✅ Connected!")
            else:
                st.session_state.connected = False
                st.error(f"Connection failed ({resp.status_code}). Check your credentials.")
        else:
            st.warning("Fill in all credential fields.")

    if st.session_state.connected:
        st.markdown("---")
        st.markdown("**Status:** 🟢 Connected")
        st.caption(f"{len(st.session_state.projects)} project(s) loaded")


# ─── Main Area ───────────────────────────────────────────────────────────────

st.markdown("# 🎫 Jira Ticket Generator")
st.markdown("Upload a CSV, map columns to Jira fields, and bulk-create tickets.")

if not st.session_state.connected:
    st.info("👈 Enter your Jira credentials in the sidebar to get started.")
    st.stop()

# ── Step 1: Upload CSV ────────────────────────────────────────────────────────
st.markdown("---")
st.markdown("### Step 1 — Upload your CSV")
uploaded_file = st.file_uploader("Choose a CSV file", type=["csv"])

df = None
if uploaded_file:
    try:
        df = pd.read_csv(uploaded_file)
        st.success(f"✅ Loaded **{len(df)} rows** × **{len(df.columns)} columns**")
        with st.expander("Preview data", expanded=False):
            st.dataframe(df.head(10), use_container_width=True)
    except Exception as e:
        st.error(f"Could not read CSV: {e}")
        df = None

if df is None:
    st.stop()

# ── Step 2: Pick Project & Issue Type ─────────────────────────────────────────
st.markdown("---")
st.markdown("### Step 2 — Select project & issue type")

col1, col2 = st.columns(2)
with col1:
    project_options = {p["key"]: f"{p['name']} ({p['key']})" for p in st.session_state.projects}
    selected_project_key = st.selectbox(
        "Project",
        options=list(project_options.keys()),
        format_func=lambda k: project_options[k],
    )

with col2:
    if selected_project_key:
        if not st.session_state.issue_types or st.session_state.get("last_project") != selected_project_key:
            with st.spinner("Fetching issue types…"):
                st.session_state.issue_types = get_issue_types(
                    base_url.rstrip("/"), email, api_token, selected_project_key
                )
            st.session_state["last_project"] = selected_project_key

        issue_type_options = {it["id"]: it["name"] for it in st.session_state.issue_types}
        selected_it_id = st.selectbox(
            "Issue Type",
            options=list(issue_type_options.keys()),
            format_func=lambda k: issue_type_options[k],
        )
    else:
        selected_it_id = None

# ── Step 3: Fetch & Map Fields ────────────────────────────────────────────────
st.markdown("---")
st.markdown("### Step 3 — Map CSV columns to Jira fields")

if selected_project_key and selected_it_id:
    fetch_key = f"{selected_project_key}_{selected_it_id}"
    if st.session_state.get("last_fetch_key") != fetch_key:
        with st.spinner("Fetching Jira fields…"):
            st.session_state.fields_meta = get_custom_fields(
                base_url.rstrip("/"), email, api_token, selected_project_key, selected_it_id
            )
        st.session_state["last_fetch_key"] = fetch_key

    fields_meta = st.session_state.fields_meta
    required_fields = {k: v for k, v in fields_meta.items() if v.get("required")}
    optional_fields = {k: v for k, v in fields_meta.items() if not v.get("required")}

    csv_columns = ["(skip)"] + list(df.columns)

    # Show required fields first, then optional
    field_mapping = {}   # field_id -> csv_column

    def render_field_mapper(field_id, field_meta, label_suffix=""):
        name = field_meta.get("name", field_id)
        schema_type = field_meta.get("schema", {}).get("type", "?")
        display_name = f"{name}{label_suffix}"
        col_a, col_b = st.columns([2, 3])
        with col_a:
            st.markdown(
                f'<div style="padding: 6px 0; color: #c9d1d9; font-size: 14px;">'
                f'{display_name} <span class="pill">{schema_type}</span><br>'
                f'<span style="color:#8b949e; font-size:11px;">{field_id}</span></div>',
                unsafe_allow_html=True,
            )
        with col_b:
            default_idx = 0
            # Auto-match by name similarity
            for i, col in enumerate(csv_columns[1:], 1):
                if col.lower().replace(" ", "") == name.lower().replace(" ", ""):
                    default_idx = i
                    break
            chosen = st.selectbox(
                f"Map: {name}",
                options=csv_columns,
                index=default_idx,
                key=f"map_{field_id}",
                label_visibility="collapsed",
            )
        return chosen

    # Required
    if required_fields:
        st.markdown("**Required fields** *(must map all to proceed)*")
        for fid, fmeta in required_fields.items():
            field_mapping[fid] = (render_field_mapper(fid, fmeta, " *"), fmeta)

    # Optional (collapsed)
    if optional_fields:
        with st.expander(f"Optional fields ({len(optional_fields)} available)", expanded=False):
            for fid, fmeta in optional_fields.items():
                field_mapping[fid] = (render_field_mapper(fid, fmeta), fmeta)

    # Validate required coverage
    unmapped_required = [
        fields_meta[fid]["name"]
        for fid, (col, _) in field_mapping.items()
        if fid in required_fields and col == "(skip)"
    ]
    if unmapped_required:
        st.warning(f"⚠️ Required fields not mapped: {', '.join(unmapped_required)}")

    # ── Step 4: Generate Tickets ──────────────────────────────────────────────
    st.markdown("---")
    st.markdown("### Step 4 — Generate tickets")

    dry_run = st.checkbox("Dry run (validate payload without creating tickets)", value=True)

    col_run, col_reset = st.columns([2, 1])
    with col_run:
        run_label = "🧪 Run Dry Run" if dry_run else f"🚀 Create {len(df)} Tickets in Jira"
        run_clicked = st.button(run_label, use_container_width=True)
    with col_reset:
        if st.button("Clear results", use_container_width=True):
            st.session_state.results = []

    if run_clicked:
        if unmapped_required:
            st.error("Map all required fields before generating tickets.")
        else:
            results = []
            progress = st.progress(0)
            status_placeholder = st.empty()

            for idx, row in df.iterrows():
                fields_payload = {}

                for fid, (csv_col, fmeta) in field_mapping.items():
                    if csv_col == "(skip)":
                        continue
                    raw = row.get(csv_col)
                    # Description needs ADF format
                    if fid == "description":
                        value = build_adf_description(str(raw)) if raw and str(raw).lower() != "nan" else None
                    else:
                        value = build_field_value(fmeta, raw)

                    if value is not None:
                        fields_payload[fid] = value

                # Always inject project + issue type
                fields_payload["project"] = {"key": selected_project_key}
                fields_payload["issuetype"] = {"id": selected_it_id}

                payload = {"fields": fields_payload}

                if dry_run:
                    results.append({
                        "row": idx + 1,
                        "status": "dry_run",
                        "message": "Payload OK (dry run)",
                        "key": "—",
                        "payload": json.dumps(payload, indent=2),
                    })
                else:
                    ok, resp = create_issue(base_url.rstrip("/"), email, api_token, payload)
                    if ok:
                        issue_key = resp.json().get("key", "?")
                        results.append({
                            "row": idx + 1,
                            "status": "success",
                            "message": "Created",
                            "key": issue_key,
                            "payload": "",
                        })
                    else:
                        try:
                            err_msg = resp.json().get("errors") or resp.json().get("errorMessages") or resp.text
                        except Exception:
                            err_msg = resp.text
                        results.append({
                            "row": idx + 1,
                            "status": "error",
                            "message": str(err_msg),
                            "key": "—",
                            "payload": json.dumps(payload, indent=2),
                        })

                progress.progress((idx + 1) / len(df))
                status_placeholder.caption(f"Processing row {idx + 1} / {len(df)}…")

            st.session_state.results = results
            status_placeholder.empty()
            progress.empty()

    # ── Results ───────────────────────────────────────────────────────────────
    if st.session_state.results:
        results = st.session_state.results
        n_ok = sum(1 for r in results if r["status"] in ("success", "dry_run"))
        n_err = sum(1 for r in results if r["status"] == "error")

        st.markdown("---")
        st.markdown("### Results")

        m1, m2, m3 = st.columns(3)
        m1.metric("Total rows", len(results))
        m2.metric("✅ Success / Dry run", n_ok)
        m3.metric("❌ Errors", n_err)

        for r in results:
            if r["status"] == "success":
                css = "status-success"
                icon = "✅"
            elif r["status"] == "dry_run":
                css = "status-skip"
                icon = "🧪"
            else:
                css = "status-error"
                icon = "❌"

            st.markdown(
                f'<div class="{css}">'
                f'{icon} Row {r["row"]} — <b>{r["key"]}</b> — {r["message"]}'
                f"</div>",
                unsafe_allow_html=True,
            )
            if r.get("payload"):
                with st.expander(f"Payload — row {r['row']}", expanded=False):
                    st.code(r["payload"], language="json")

        # CSV export
        if not all(r["status"] == "dry_run" for r in results):
            export_df = pd.DataFrame(
                [{"Row": r["row"], "Key": r["key"], "Status": r["status"], "Message": r["message"]}
                 for r in results]
            )
            st.download_button(
                "⬇️ Download results CSV",
                data=export_df.to_csv(index=False),
                file_name="jira_ticket_results.csv",
                mime="text/csv",
            )

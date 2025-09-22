import streamlit as st
import pandas as pd
from datetime import datetime, date, time, timedelta
import json, os, io, csv, smtplib
from email.message import EmailMessage
from heapq import heapify, heappop, heappush

# Optional ICS parsing
try:
    from ics import Calendar
    IMPORT_ICS = True
except Exception:
    IMPORT_ICS = False

# -------------------- App meta --------------------
APP_VERSION = "06"
DATA_FILE = "carpooling_data.json"
MAX_USERS = 10
MAX_PER_CAR = 5

st.set_page_config(page_title=f"Carpooling App v{APP_VERSION}", layout="wide")
st.markdown("""
<style>
body { background: #f7f7f8; color: #111; font-family: "Segoe UI", Roboto, Arial, sans-serif; }
.primary { background: linear-gradient(180deg,#d9d9d9,#bfbfbf); color:#0a0a0a; font-weight:700; border-radius:8px; padding:6px 10px; }
.important { background: linear-gradient(180deg,#262626,#000); color:#fff; font-weight:700; border-radius:8px; padding:6px 10px; }
.small-note { color:#666; font-size:12px; }
</style>
""", unsafe_allow_html=True)

st.title("🚗 Carpooling App — Versión 06 (Depurada)")
st.caption("Paleta: blanco/gris/negro/plateado · Festivos desde ICS/CSV · Notificaciones opcionales por email")

# -------------------- Persistence helpers --------------------
def time_to_str(t):
    if t is None: return None
    if isinstance(t, str): return t
    return f"{t.hour:02d}:{t.minute:02d}"

def str_to_time(s):
    if s is None: return None
    if isinstance(s, time): return s
    try:
        hh, mm = s.split(":")
        return time(int(hh), int(mm))
    except Exception:
        return None

def save_state(path=DATA_FILE):
    try:
        data = {
            "version": APP_VERSION,
            "users": {},
            "holidays": sorted(list(st.session_state.get("holidays", []))),
            "assignments": {},
            "driver_count": st.session_state.get("driver_count", {}),
            "history": st.session_state.get("history", [])
        }
        for name,u in st.session_state.get("users", {}).items():
            sch = {}
            for d,s in u.get("schedules", {}).items():
                sch[d] = {"start": time_to_str(s["start"]), "end": time_to_str(s["end"])}
            data["users"][name] = {"email": u.get("email"), "schedules": sch}
        for d,info in st.session_state.get("assignments", {}).items():
            data["assignments"][d] = {"ida":[],"vuelta":[],"drivers":info.get("drivers",{})}
            for v in info.get("ida", []):
                data["assignments"][d]["ida"].append({"occupants": v["occupants"], "departure": time_to_str(v["departure"])})
            for v in info.get("vuelta", []):
                data["assignments"][d]["vuelta"].append({"occupants": v["occupants"], "departure": time_to_str(v["departure"])})
        with open(path,"w",encoding="utf-8") as f:
            json.dump(data,f,indent=2,ensure_ascii=False)
        st.success(f"Estado guardado en {path}")
    except Exception as e:
        st.error(f"Error guardando estado: {e}")

def load_state(path=DATA_FILE):
    if not os.path.exists(path):
        st.info("No existe archivo persistente.")
        return
    try:
        with open(path,"r",encoding="utf-8") as f:
            data = json.load(f)
        # users
        users = {}
        for name,u in data.get("users", {}).items():
            schedules = {}
            for d,s in u.get("schedules", {}).items():
                schedules[d] = {"start": str_to_time(s.get("start")), "end": str_to_time(s.get("end"))}
            users[name] = {"email": u.get("email"), "schedules": schedules}
        st.session_state["users"] = users
        st.session_state["holidays"] = set(data.get("holidays", []))
        # assignments
        assigns = {}
        for d,info in data.get("assignments", {}).items():
            ida = [{"occupants":v["occupants"], "departure": str_to_time(v.get("departure"))} for v in info.get("ida",[])]
            vuelta = [{"occupants":v["occupants"], "departure": str_to_time(v.get("departure"))} for v in info.get("vuelta",[])]
            assigns[d] = {"ida": ida, "vuelta": vuelta, "drivers": info.get("drivers", {})}
        st.session_state["assignments"] = assigns
        st.session_state["driver_count"] = data.get("driver_count", {})
        st.session_state["history"] = data.get("history", [])
        st.success(f"Estado cargado desde {path}")
    except Exception as e:
        st.error(f"Error cargando estado: {e}")

# Initialize session keys
if "users" not in st.session_state: st.session_state["users"] = {}
if "holidays" not in st.session_state: st.session_state["holidays"] = set()
if "assignments" not in st.session_state: st.session_state["assignments"] = {}
if "driver_count" not in st.session_state: st.session_state["driver_count"] = {}
if "history" not in st.session_state: st.session_state["history"] = []
if "version" not in st.session_state: st.session_state["version"] = APP_VERSION

# Auto-load if file exists
if os.path.exists(DATA_FILE) and not st.session_state.get("_loaded_once", False):
    load_state(DATA_FILE)
    st.session_state["_loaded_once"] = True

# -------------------- Holidays: CSV or ICS or URL --------------------
st.header("📆 Festivos (ICS/CSV) — Benavente / Nacionales")
col1,col2 = st.columns([2,1])
with col1:
    st.info("Sube un CSV con columna 'fecha' (YYYY-MM-DD) o un ICS. También puedes pegar URL ICS.")
    uploaded_csv = st.file_uploader("Subir CSV de festivos (opcional)", type=["csv"])
    uploaded_ics = st.file_uploader("Subir ICS (opcional)", type=["ics"]) if IMPORT_ICS else None
    ics_url = st.text_input("Pegar URL de ICS (opcional)")
with col2:
    if st.button("Borrar festivos cargados"):
        st.session_state["holidays"] = set()
        st.success("Festivos eliminados de sesión.")

def parse_csv_holidays(file):
    s=set()
    try:
        txt = file.getvalue().decode("utf-8")
        rdr = csv.DictReader(io.StringIO(txt))
        for r in rdr:
            if "fecha" in r and r["fecha"]:
                try:
                    d = datetime.strptime(r["fecha"].strip(), "%Y-%m-%d").date()
                    s.add(d.strftime("%Y-%m-%d"))
                except:
                    continue
    except Exception:
        pass
    return s

def parse_ics_bytes(b):
    s=set()
    try:
        if not IMPORT_ICS:
            return s
        cal = Calendar(b.decode("utf-8"))
        for e in cal.events:
            dt = e.begin.date()
            s.add(dt.strftime("%Y-%m-%d"))
    except Exception:
        pass
    return s

new_h = set()
if uploaded_csv:
    new_h |= parse_csv_holidays(uploaded_csv)
if uploaded_ics and IMPORT_ICS:
    new_h |= parse_ics_bytes(uploaded_ics.getvalue())
if ics_url:
    try:
        import requests
        r = requests.get(ics_url, timeout=10)
        if r.ok and IMPORT_ICS:
            new_h |= parse_ics_bytes(r.content)
    except Exception:
        pass
if new_h:
    st.session_state["holidays"] = new_h
    st.success(f"{len(new_h)} festivos cargados.")

if st.session_state["holidays"]:
    st.write("Festivos cargados (ej.):", list(sorted(st.session_state["holidays"]))[:10])

# -------------------- Month selection & workdays --------------------
st.sidebar.header("Configuración mes")
year = st.sidebar.number_input("Año", min_value=2024, max_value=2100, value=datetime.now().year)
month = st.sidebar.number_input("Mes (1-12)", min_value=1, max_value=12, value=datetime.now().month)

def month_workdays(year, month, holidays):
    start = date(year, month, 1)
    end = date(year + (1 if month==12 else 0), 1 if month==12 else month+1, 1)
    d = start
    days=[]
    while d < end:
        ds = d.strftime("%Y-%m-%d")
        if d.weekday() < 5 and ds not in holidays:
            days.append(ds)
        d = d + timedelta(days=1)
    return days

workdays = month_workdays(year, month, st.session_state.get("holidays", set()))
st.sidebar.write(f"Días hábiles en {year}-{month:02d}: {len(workdays)}")

# -------------------- Registration UI --------------------
st.header("1) Registro - Nombre + Email")
with st.form("register"):
    name = st.text_input("Nombre completo")
    email = st.text_input("Email personal")
    submitted = st.form_submit_button("Añadir / Actualizar usuario")
    if submitted:
        if not name or not email:
            st.error("Nombre y email obligatorios.")
        elif name not in st.session_state["users"] and len(st.session_state["users"]) >= MAX_USERS:
            st.error("Máximo 10 usuarios alcanzado.")
        else:
            st.session_state["users"].setdefault(name, {"email":email, "schedules":{}})
            st.session_state["users"][name]["email"] = email
            st.success(f"Usuario {name} registrado/actualizado.")

if st.session_state["users"]:
    st.subheader("Usuarios registrados")
    for u,info in st.session_state["users"].items():
        st.write(f"- **{u}** — {info.get('email')} — {len(info.get('schedules',{}))} días con horario")

# -------------------- Edit schedules per user --------------------
st.header("2) Introducir horarios por día (por usuario)")
if not st.session_state["users"]:
    st.info("Registra usuarios primero.")
else:
    user_sel = st.selectbox("Selecciona usuario", options=list(st.session_state["users"].keys()))
    st.write(f"Editando horarios para: **{user_sel}**")
    if not workdays:
        st.info("No hay días hábiles para el mes seleccionado (ver festivos / mes).")
    else:
        cols = st.columns([2,2,1])
        cols[0].write("Fecha")
        cols[1].write("Inicio | Fin")
        for d in workdays:
            exists = st.session_state["users"][user_sel]["schedules"].get(d)
            default_s = exists["start"] if exists else time(9,0)
            default_e = exists["end"] if exists else time(17,0)
            s = st.time_input(f"Inicio {d}", key=f"{user_sel}_{d}_s", value=default_s)
            e = st.time_input(f"Fin {d}", key=f"{user_sel}_{d}_e", value=default_e)
            st.session_state["users"][user_sel]["schedules"][d] = {"start": s, "end": e}
        st.success("Horarios guardados en sesión. Guarda persistente para conservarlos entre reinicios.")

# -------------------- Assignment logic (optimized) --------------------
st.header("3) Generar / Previsualizar cuadrante (IDA & VUELTA)")

def time_to_min(t):
    return t.hour*60 + t.minute

def min_to_timeobj(m):
    if m < 0: m = 0
    if m >= 24*60: m = 24*60-1
    return time(m//60, m%60)

def build_groups_for_day(day, users):
    # users: dict name -> {'schedules':{...}}
    avail=[]
    for name,dat in users.items():
        s = dat["schedules"].get(day)
        if s:
            avail.append({"name": name, "start": s["start"], "end": s["end"]})
    if not avail:
        return [{"occupants":[],"departure":None},{"occupants":[],"departure":None}], [{"occupants":[],"departure":None},{"occupants":[],"departure":None}]
    # IDA: sort by start
    sorted_start = sorted(avail, key=lambda x:(time_to_min(x["start"]), x["name"]))
    ida = []
    for i in range(0,len(sorted_start), MAX_PER_CAR):
        group = sorted_start[i:i+MAX_PER_CAR]
        earliest = min(time_to_min(g["start"]) for g in group)
        depart = max(0, earliest - 45)
        ida.append({"occupants":[g["name"] for g in group], "departure": min_to_timeobj(depart)})
    while len(ida) < 2: ida.append({"occupants":[],"departure":None})
    # VUELTA: greedy window of 60 min
    sorted_end = sorted(avail, key=lambda x:(time_to_min(x["end"]), x["name"]))
    vuelta=[]
    rem = sorted_end.copy()
    while rem:
        seed = rem[0]
        window = time_to_min(seed["end"]) + 60
        grp=[]
        j=0
        while j < len(rem) and len(grp) < MAX_PER_CAR:
            if time_to_min(rem[j]["end"]) <= window:
                grp.append(rem[j])
                rem.pop(j)
            else:
                j += 1
        if len(grp) == MAX_PER_CAR:
            depart = max(time_to_min(g["end"]) for g in grp)
        else:
            depart = time_to_min(seed["end"]) + 60
        vuelta.append({"occupants":[g["name"] for g in grp], "departure": min_to_timeobj(depart)})
    while len(vuelta) < 2: vuelta.append({"occupants":[],"departure":None})
    return ida[:2], vuelta[:2]

def assign_drivers(all_days, temp_assign, users):
    # We will scan days chronologically and for each vehicle slot assign driver among that vehicle's ida occupants
    # Using min-heap keyed by (driver_count, name) we can pick min quickly among eligible
    users_list = list(users.keys())
    driver_count = {u: st.session_state.get("driver_count",{}).get(u,0) for u in users_list}
    drivers = {}
    for d in sorted(all_days):
        drivers[d] = {}
        for idx,veh in enumerate(temp_assign[d]["ida"], start=1):
            occ = veh["occupants"]
            if not occ:
                drivers[d][f"coche{idx}"] = None
                continue
            # choose occupant with minimal driver_count (ties by name)
            candidate = min(occ, key=lambda x: (driver_count.get(x,0), x))
            drivers[d][f"coche{idx}"] = candidate
            driver_count[candidate] = driver_count.get(candidate,0) + 1
    return drivers, driver_count

def generate_full_assignments():
    users = st.session_state.get("users",{})
    days = workdays
    temp = {}
    for d in days:
        ida, vuelta = build_groups_for_day(d, users)
        temp[d] = {"ida": ida, "vuelta": vuelta}
    drivers_map, new_driver_counts = assign_drivers(days, temp, users)
    full = {}
    for d in days:
        drivers = {f"coche{i}": drivers_map[d].get(f"coche{i}") for i in (1,2)}
        full[d] = {"ida": temp[d]["ida"], "vuelta": temp[d]["vuelta"], "drivers": drivers}
    return full, new_driver_counts

# Buttons
colA,colB = st.columns([2,1])
with colB:
    if st.button("🔍 Previsualizar cuadrante", key="preview"):
        if not st.session_state["users"]:
            st.warning("Necesitas registrar usuarios y horarios.")
        else:
            assigns, dcount = generate_full_assignments()
            st.session_state["assignments"] = assigns
            st.session_state["driver_count"] = dcount
            st.session_state["history"].append({"type":"preview","timestamp":datetime.now().isoformat()})
            save_state(DATA_FILE)
            st.success("Previsualización generada y guardada en sesión.")
with colA:
    if st.button("💾 Generar cuadrante definitivo", key="final"):
        if not st.session_state["users"]:
            st.warning("Necesitas registrar usuarios y horarios.")
        else:
            assigns, dcount = generate_full_assignments()
            st.session_state["assignments"] = assigns
            st.session_state["driver_count"] = dcount
            st.session_state["history"].append({"type":"final","timestamp":datetime.now().isoformat(),"version":APP_VERSION})
            save_state(DATA_FILE)
            st.success("Cuadrante definitivo generado y persistido.")

# -------------------- Notifications (SMTP) --------------------
# Read SMTP from st.secrets if present, otherwise UI will be used when sending
SMTP_CONF = {
    "server": None, "port": None, "user": None, "password": None, "from_name": "Carpooling App"
}
if st.secrets.get("SMTP_SERVER"):
    SMTP_CONF["server"] = st.secrets["SMTP_SERVER"]
    SMTP_CONF["port"]   = int(st.secrets.get("SMTP_PORT","587"))
    SMTP_CONF["user"]   = st.secrets.get("SMTP_USER")
    SMTP_CONF["password"]= st.secrets.get("SMTP_PASSWORD")
    SMTP_CONF["from_name"]= st.secrets.get("EMAIL_FROM_DISPLAY","Carpooling App")

def send_email(to_email, subject, body, attachment_bytes=None, attachment_name="cuadrante.xlsx"):
    cfg = SMTP_CONF
    # if secrets not configured, try sidebar inputs
    if not cfg["server"]:
        cfg["server"] = st.session_state.get("_smtp_server")
        cfg["port"] = st.session_state.get("_smtp_port")
        cfg["user"] = st.session_state.get("_smtp_user")
        cfg["password"] = st.session_state.get("_smtp_password")
        cfg["from_name"] = st.session_state.get("_smtp_fromname","Carpooling App")
    if not cfg["server"] or not cfg["user"] or not cfg["password"]:
        raise Exception("SMTP no configurado (usa st.secrets o la configuración lateral).")
    msg = EmailMessage()
    msg["From"] = f"{cfg['from_name']} <{cfg['user']}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment_bytes:
        msg.add_attachment(attachment_bytes, maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=attachment_name)
    with smtplib.SMTP(cfg["server"], int(cfg.get("port",587)), timeout=30) as smtp:
        smtp.starttls()
        smtp.login(cfg["user"], cfg["password"])
        smtp.send_message(msg)

def build_excel_bytes(assignments, driver_count):
    rows=[]
    for d,info in assignments.items():
        for i,veh in enumerate(info["ida"], start=1):
            rows.append({"Fecha":d,"Trayecto":"Ida","Coche":f"Coche {i}","Conductor":info["drivers"].get(f"coche{i}"),"Hora":time_to_str(veh["departure"]) if veh["departure"] else "","Usuarios":", ".join(veh["occupants"])})
        for i,veh in enumerate(info["vuelta"], start=1):
            rows.append({"Fecha":d,"Trayecto":"Vuelta","Coche":f"Coche {i}","Conductor":info["drivers"].get(f"coche{i}"),"Hora":time_to_str(veh["departure"]) if veh["departure"] else "","Usuarios":", ".join(veh["occupants"])})
    df = pd.DataFrame(rows)
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Calendario")
        pd.DataFrame(list(driver_count.items()), columns=["Usuario","Veces conductor"]).to_excel(writer, index=False, sheet_name="Resumen conductores")
    return out.getvalue()

def notify_all(subject_short, message_short):
    assigns = st.session_state.get("assignments",{})
    if not assigns:
        st.warning("No hay cuadrante para notificar.")
        return
    excel = build_excel_bytes(assigns, st.session_state.get("driver_count",{}))
    errors=[]
    for name,data in st.session_state["users"].items():
        email = data.get("email")
        if not email:
            continue
        # compose personal summary (simple)
        personal=[]
        for d,info in assigns.items():
            for i,veh in enumerate(info["ida"], start=1):
                if name in veh["occupants"] or info["drivers"].get(f"coche{i}") == name:
                    personal.append(f"{d} Ida Coche{i} Conductor:{info['drivers'].get(f'coche{i}')} Hora:{time_to_str(veh['departure'])}")
            for i,veh in enumerate(info["vuelta"], start=1):
                if name in veh["occupants"] or info["drivers"].get(f"coche{i}") == name:
                    personal.append(f"{d} Vuelta Coche{i} Conductor:{info['drivers'].get(f'coche{i}')} Hora:{time_to_str(veh['departure'])}")
        body = f"Hola {name},\n\n{message_short}\n\nTus asignaciones:\n" + ("\n".join(personal) if personal else "Ninguna") + "\n\nSaludos,\nCarpooling App"
        try:
            send_email(email, f"[Carpooling] {subject_short}", body, attachment_bytes=excel, attachment_name=f"cuadrante_{year}_{month:02d}.xlsx")
        except Exception as e:
            errors.append((email,str(e)))
    if errors:
        st.warning(f"No se pudieron notificar {len(errors)} destinatarios. Revisa SMTP y logs.")
    else:
        st.success("Notificaciones enviadas (o intentadas) a todos los usuarios.")

# Sidebar SMTP quick inputs (for non-technical users if no st.secrets)
st.sidebar.markdown("---")
st.sidebar.write("SMTP (opcional, usa secrets en Streamlit Cloud para mayor seguridad)")
st.sidebar.text_input("SMTP server", key="_smtp_server", value=st.session_state.get("_smtp_server","smtp.gmail.com"))
st.sidebar.number_input("SMTP port", key="_smtp_port", value=int(st.session_state.get("_smtp_port",587)))
st.sidebar.text_input("SMTP user", key="_smtp_user", value=st.session_state.get("_smtp_user",""))
st.sidebar.text_input("SMTP password", type="password", key="_smtp_password", value=st.session_state.get("_smtp_password",""))
st.sidebar.text_input("From name", key="_smtp_fromname", value=st.session_state.get("_smtp_fromname","Carpooling App"))

# Provide notify button
if st.button("📤 Enviar notificación por email a todos (si SMTP configurado)"):
    try:
        notify_all("Cuadrante actualizado", "Se ha actualizado el cuadrante. Adjunto el archivo con los detalles.")
    except Exception as e:
        st.error(f"Error enviando notificaciones: {e}")

# -------------------- Display quadrant (clean) --------------------
st.header("4) Cuadrante mensual — vista")
if not st.session_state.get("assignments"):
    st.info("No hay cuadrante generado. Haz Previsualizar o Generar definitivo.")
else:
    for d in sorted(st.session_state["assignments"].keys()):
        st.markdown(f"### {d} — {datetime.strptime(d,'%Y-%m-%d').strftime('%A')}")
        day = st.session_state["assignments"][d]
        st.markdown("**➡️ IDA**")
        for i,veh in enumerate(day["ida"], start=1):
            driver = day["drivers"].get(f"coche{i}") or "N/A"
            st.markdown(f"- 🚘 **Coche {i}** — **Conductor:** **{driver}**  | Salida: `{time_to_str(veh['departure']) if veh['departure'] else 'N/A'}`")
            st.markdown(f"  - Pasajeros: {', '.join(veh['occupants']) if veh['occupants'] else 'Vacío'}")
        st.markdown("**⬅️ VUELTA**")
        for i,veh in enumerate(day["vuelta"], start=1):
            driver = day["drivers"].get(f"coche{i}") or "N/A"
            st.markdown(f"- 🚘 **Coche {i}** — **Conductor:** **{driver}**  | Regreso: `{time_to_str(veh['departure']) if veh['departure'] else 'N/A'}`")
            st.markdown(f"  - Pasajeros: {', '.join(veh['occupants']) if veh['occupants'] else 'Vacío'}")
        st.markdown("---")

# -------------------- Swap driver (1+ day ahead) --------------------
st.header("5) Solicitar cambio de conductor (1+ días antes)")
if st.session_state.get("assignments"):
    days_opt = sorted(st.session_state["assignments"].keys())
    swap_day = st.selectbox("Día", options=days_opt, key="swap_day")
    swap_car = st.selectbox("Coche", options=["coche1","coche2"], key="swap_car")
    if st.button("Solicitar intercambio de conductor"):
        info = st.session_state["assignments"][swap_day]
        car_idx = int(swap_car.replace("coche","")) - 1
        occ = info["ida"][car_idx]["occupants"]
        if not occ:
            st.error("No hay ocupantes en ese coche.")
        else:
            current = info["drivers"].get(swap_car)
            candidates = [o for o in occ if o != current]
            if not candidates:
                st.info("No hay candidatos.")
            else:
                day_dt = datetime.strptime(swap_day, "%Y-%m-%d").date()
                if day_dt <= (datetime.now().date() + timedelta(days=1)):
                    st.error("El cambio se permite con al menos 1 día de antelación.")
                else:
                    # choose candidate with minimal driver_count
                    new_driver = min(candidates, key=lambda x: st.session_state.get("driver_count",{}).get(x,0))
                    if current:
                        st.session_state["driver_count"][current] = max(0, st.session_state["driver_count"].get(current,0)-1)
                    st.session_state["driver_count"][new_driver] = st.session_state["driver_count"].get(new_driver,0)+1
                    info["drivers"][swap_car] = new_driver
                    st.session_state["history"].append({"type":"swap","fecha":swap_day,"coche":swap_car,"from":current,"to":new_driver,"timestamp":datetime.now().isoformat()})
                    save_state(DATA_FILE)
                    st.success(f"Cambio realizado: {current} → {new_driver} en {swap_day} {swap_car}")
                    # notify affected users
                    try:
                        notify_all("Cambio conductor", f"Se ha efectuado un cambio de conductor en {swap_day} {swap_car}.")
                    except Exception:
                        st.warning("No se pudieron enviar notificaciones (revisa SMTP).")
else:
    st.info("Genera cuadrante para poder solicitar cambios.")

# -------------------- Summary & Export --------------------
st.header("6) Resumen y Export")
if st.session_state.get("driver_count"):
    dfc = pd.DataFrame(list(st.session_state["driver_count"].items()), columns=["Usuario","Veces conductor"]).sort_values("Veces conductor")
    st.subheader("Veces asignado conductor")
    st.dataframe(dfc, use_container_width=True)

# trips
trips = {u:0 for u in st.session_state.get("users",{})}
for d,info in st.session_state.get("assignments",{}).items():
    for veh in info["ida"]:
        for o in veh["occupants"]:
            trips[o] = trips.get(o,0) + 1
    for veh in info["vuelta"]:
        for o in veh["occupants"]:
            trips[o] = trips.get(o,0) + 1
trips_df = pd.DataFrame(list(trips.items()), columns=["Usuario","Trayectos Totales"]).sort_values("Trayectos Totales", ascending=False)
st.subheader("Trayectos totales por usuario")
st.dataframe(trips_df, use_container_width=True)

# Download excel
if st.session_state.get("assignments"):
    excel_bytes = build_excel_bytes(st.session_state["assignments"], st.session_state.get("driver_count",{}))
    st.download_button("📥 Descargar Excel completo", data=excel_bytes, file_name=f"carpooling_{year}_{month:02d}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# -------------------- Footer --------------------
st.sidebar.markdown("---")
st.sidebar.write("Proyecto: Carpooling App")
st.sidebar.write(f"Versión: **{APP_VERSION}**")
st.sidebar.write("Recuerda: tras cambios de código: `streamlit run app_v06.py`")


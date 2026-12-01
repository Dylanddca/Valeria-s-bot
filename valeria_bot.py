# ╔══════════════════════════════════════════════════════════════════════╗
# ║  VALERIA'S BOT — Agenda y recordatorios de terapia (HVN Heaven)       ║
# ╠══════════════════════════════════════════════════════════════════════╣
# ║  La psicóloga agenda desde Discord; las citas viven en Supabase.     ║
# ║  Comandos:                                                           ║
# ║   /agendar   → elige paciente del servidor + día y hora             ║
# ║   /citas     → lista las próximas citas                             ║
# ║   /cancelar  → cancela una cita                                     ║
# ║  Recordatorios automáticos (hora de Venezuela, VET):                ║
# ║   · 4 h antes → DM a la persona                                      ║
# ║   · a la hora → DM a la persona (waiting room) + aviso a Therapists  ║
# ╚══════════════════════════════════════════════════════════════════════╝
import os, aiohttp
from datetime import datetime, timedelta, date, time
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import tasks

# ── CONFIGURACIÓN ──────────────────────────────────────────────────────
TOKEN             = os.environ["VALERIA_BOT_TOKEN"]
GUILD_ID          = 1498414113703989258
VET               = ZoneInfo("America/Caracas")
THERAPIST_ROLE_ID = 1573830639612854362
REMINDER_HOURS_BEFORE = 4

# Supabase (la misma base del Hub)
SB_URL = os.environ.get("SUPABASE_URL", "https://rmxsfdymzuuulgcxxozl.supabase.co")
SB_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]   # guárdalo en Railway → Variables
SBH = {"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}", "Content-Type": "application/json"}
TABLE = "therapy_appointments"

# ── MENSAJES ───────────────────────────────────────────────────────────
def msg_4h(h): return (f"¡Hola! Este mensaje es para recordarte que hoy es nuestra sesión "
                       f"de terapia a las {h} VET (venezuela time) 🩷\nTe espero en tu lugar seguro ✨")
MSG_START = "¡Ya estamos por iniciar! Es momento de ingresar en el waiting room 👀\nTe espero 🩷"
def msg_therapist(n): return f"Ya es la hora de atender a **{n}**."

def fmt_time(dt): return dt.astimezone(VET).strftime("%I:%M %p").lstrip("0")
def fmt_full(dt): return dt.astimezone(VET).strftime("%d/%m/%Y · %I:%M %p").lstrip("0")

# ── SUPABASE (REST) ────────────────────────────────────────────────────
async def sb(method, path, **kw):
    async with aiohttp.ClientSession() as s:
        async with s.request(method, f"{SB_URL}/rest/v1/{path}", headers=SBH, **kw) as r:
            txt = await r.text()
            if not r.ok:
                print(f"[SB] {method} {path} → {r.status}: {txt[:200]}")
                return None
            return (await r.json()) if txt.strip() else []

async def add_appt(name, discord_id, when_dt, by):
    return await sb("POST", TABLE, json={
        "patient_name": name, "patient_discord_id": str(discord_id),
        "when_vet": when_dt.astimezone(ZoneInfo("UTC")).isoformat(),
        "created_by": by, "status": "scheduled"})

async def list_appts(upcoming_only=True):
    q = f"{TABLE}?status=eq.scheduled&order=when_vet.asc"
    if upcoming_only:
        now = datetime.now(ZoneInfo("UTC")).isoformat()
        q += f"&when_vet=gte.{now}"
    return await sb("GET", q) or []

async def cancel_appt(appt_id):
    return await sb("PATCH", f"{TABLE}?id=eq.{appt_id}", json={"status": "cancelled"})

async def mark_sent(appt_id, field):
    return await sb("PATCH", f"{TABLE}?id=eq.{appt_id}", json={field: True})

# ── PARSEO DE FECHA/HORA QUE ESCRIBE LA PSICÓLOGA ──────────────────────
def parse_when(fecha: str, hora: str):
    """fecha: 'hoy', 'mañana', o DD/MM (año opcional). hora: '3:00 PM', '15:00', '3pm'."""
    f = fecha.strip().lower()
    today = datetime.now(VET).date()
    if f in ("hoy", "today"): d = today
    elif f in ("mañana", "manana", "tomorrow"): d = today + timedelta(days=1)
    else:
        parts = f.replace("-", "/").split("/")
        try:
            dd, mm = int(parts[0]), int(parts[1])
            yy = int(parts[2]) if len(parts) > 2 else today.year
            if yy < 100: yy += 2000
            d = date(yy, mm, dd)
        except Exception:
            return None
    h = hora.strip().lower().replace(".", "").replace(" ", "")
    import re as _re
    h = _re.sub(r"(\d)(am|pm)", r"\1 \2", h)
    for fmt in ("%I:%M %p", "%I %p", "%H:%M", "%I:%M%p", "%H"):
        try:
            t = datetime.strptime(h.strip(), fmt).time()
            return datetime.combine(d, t, tzinfo=VET)
        except ValueError: pass
    return None

# ── DISCORD ────────────────────────────────────────────────────────────
intents = discord.Intents.default(); intents.members = True
class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
    async def setup_hook(self):
        g = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=g)
        await self.tree.sync(guild=g)
bot = Bot()
ADMIN = app_commands.checks.has_permissions(manage_guild=True)

async def dm(member, content, view=None):
    try: await member.send(content, view=view); return True
    except Exception as e: print(f"[DM] {member}: {e}"); return False

def therapists(guild):
    role = guild.get_role(THERAPIST_ROLE_ID)
    return list(role.members) if role else []

class AttendedView(discord.ui.View):
    def __init__(self, name, appt_id=None):
        super().__init__(timeout=None); self.name = name; self.appt_id = appt_id
    @discord.ui.button(label="✅ Atendido", style=discord.ButtonStyle.success)
    async def mark(self, interaction, button):
        button.disabled = True
        button.label = f"✅ Atendido · {datetime.now(VET).strftime('%I:%M %p').lstrip('0')}"
        await interaction.response.edit_message(view=self)
        if self.appt_id:
            await sb("PATCH", f"{TABLE}?id=eq.{self.appt_id}", json={"status": "attended"})

# ── /agendar (menú de botones) ─────────────────────────────────────────
# Horas disponibles por defecto (puedes editarlas). Se muestran como botones.
HORAS_DISPONIBLES = ["10:30 AM", "11:30 AM", "2:00 PM", "3:00 PM", "4:00 PM"]

def _dias_proximos(n=7):
    """[(etiqueta, date)] para los próximos n días, empezando hoy."""
    dias_es = ["Lun","Mar","Mié","Jue","Vie","Sáb","Dom"]
    hoy = datetime.now(VET).date()
    out = []
    for i in range(n):
        d = hoy + timedelta(days=i)
        if i == 0: etq = "Hoy"
        elif i == 1: etq = "Mañana"
        else: etq = f"{dias_es[d.weekday()]} {d.day}"
        out.append((etq, d))
    return out

class PacienteSelect(discord.ui.UserSelect):
    def __init__(self, d, hora):
        super().__init__(placeholder="Elige al paciente", min_values=1, max_values=1)
        self.d = d; self.hora = hora
    async def callback(self, interaction: discord.Interaction):
        paciente = self.values[0]
        when = parse_when(self.d.strftime("%d/%m/%Y"), self.hora)
        if not when:
            await interaction.response.edit_message(content="⚠️ Error con la fecha/hora.", view=None); return
        res = await add_appt(paciente.display_name, paciente.id, when, interaction.user.display_name)
        if res is None:
            await interaction.response.edit_message(content="❌ No pude guardar la cita. Intenta de nuevo.", view=None); return
        await interaction.response.edit_message(
            content=(f"✅ **Cita agendada**\n**Paciente:** {paciente.mention}\n"
                     f"**Cuándo:** {fmt_full(when)} VET\n\n"
                     f"El bot le avisará 4 horas antes y a la hora exacta."), view=None)

class PacienteView(discord.ui.View):
    def __init__(self, d, hora):
        super().__init__(timeout=180)
        self.add_item(PacienteSelect(d, hora))

class HoraView(discord.ui.View):
    def __init__(self, d):
        super().__init__(timeout=180); self.d = d
        for h in HORAS_DISPONIBLES:
            self.add_item(self._boton(h))
    def _boton(self, hora):
        b = discord.ui.Button(label=hora, style=discord.ButtonStyle.primary)
        async def cb(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content=f"**{self.d.strftime('%d/%m/%Y')}** a las **{hora}** — ¿a quién atiendes?",
                view=PacienteView(self.d, hora))
        b.callback = cb
        return b

class DiaView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        for etq, d in _dias_proximos(7):
            self.add_item(self._boton(etq, d))
    def _boton(self, etq, d):
        b = discord.ui.Button(label=etq, style=discord.ButtonStyle.secondary)
        async def cb(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content=f"Día **{etq}** ({d.strftime('%d/%m')}). ¿A qué hora?",
                view=HoraView(d))
        b.callback = cb
        return b

@bot.tree.command(name="agendar", description="Agendar una sesión (elige día, hora y paciente)")
@ADMIN
async def agendar(interaction: discord.Interaction):
    await interaction.response.send_message("🗓️ **Agendar sesión** — elige el día:", view=DiaView(), ephemeral=True)

# ── /citas ─────────────────────────────────────────────────────────────
@bot.tree.command(name="citas", description="Ver las próximas sesiones agendadas")
@ADMIN
async def citas(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    appts = await list_appts()
    if not appts:
        await interaction.followup.send("No hay sesiones agendadas próximamente.", ephemeral=True); return
    lines = []
    for a in appts[:25]:
        when = datetime.fromisoformat(a["when_vet"])
        lines.append(f"`#{a['id']}` **{a['patient_name']}** — {fmt_full(when)} VET")
    await interaction.followup.send("**Próximas sesiones:**\n" + "\n".join(lines), ephemeral=True)

# ── /cancelar ──────────────────────────────────────────────────────────
@bot.tree.command(name="cancelar", description="Cancelar una sesión agendada")
@app_commands.describe(id_cita="El número de la cita (lo ves con /citas)")
@ADMIN
async def cancelar(interaction: discord.Interaction, id_cita: int):
    await interaction.response.defer(ephemeral=True)
    res = await cancel_appt(id_cita)
    if res is None:
        await interaction.followup.send("❌ No pude cancelar. Revisa el número con /citas.", ephemeral=True); return
    await interaction.followup.send(f"🗑️ Cita `#{id_cita}` cancelada.", ephemeral=True)

@agendar.error
@citas.error
@cancelar.error
async def _err(interaction, error):
    try: await interaction.response.send_message("⛔ Solo quien administra puede usar este comando.", ephemeral=True)
    except Exception: pass

# ── RECORDATORIOS (cada minuto) ────────────────────────────────────────
@tasks.loop(minutes=1)
async def scheduler():
    try: appts = await list_appts()
    except Exception as e: print(f"[LOOP] {e}"); return
    guild = bot.get_guild(GUILD_ID)
    if not guild: print("[BOT] servidor no encontrado"); return
    now = datetime.now(ZoneInfo("UTC"))
    for a in appts:
        when = datetime.fromisoformat(a["when_vet"])
        diff = (when - now).total_seconds() / 60.0
        member = guild.get_member(int(a["patient_discord_id"]))
        # 4 h antes
        if 0 <= diff - REMINDER_HOURS_BEFORE*60 < 1 and not a.get("reminder_4h_sent"):
            if member: await dm(member, msg_4h(fmt_time(when)))
            else: print(f"[AVISO] miembro {a['patient_discord_id']} no está en el server (4h, {a['patient_name']})")
            await mark_sent(a["id"], "reminder_4h_sent")
        # a la hora
        if 0 <= diff < 1 and not a.get("reminder_start_sent"):
            if member: await dm(member, MSG_START)
            else: print(f"[AVISO] miembro {a['patient_discord_id']} no está en el server (inicio, {a['patient_name']})")
            for th in therapists(guild):
                await dm(th, msg_therapist(a["patient_name"]), view=AttendedView(a["patient_name"], a["id"]))
            await mark_sent(a["id"], "reminder_start_sent")

@scheduler.before_loop
async def _w(): await bot.wait_until_ready()

@bot.event
async def on_ready():
    print(f"Valeria's Bot conectado como {bot.user}")
    g = bot.get_guild(GUILD_ID)
    if g:
        try: await g.chunk(); print(f"[BOT] miembros cargados: {len(g.members)}/{g.member_count}")
        except Exception as e: print(f"[BOT] chunk falló: {e}")
    else:
        print("[BOT] ⚠️ no encuentro el servidor (revisa GUILD_ID o que el bot esté dentro)")
    if not scheduler.is_running(): scheduler.start()

bot.run(TOKEN)

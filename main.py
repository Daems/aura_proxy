import os
import random
import uuid
from typing import List, Optional, Dict

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from openai import OpenAI

# ====== OpenAI ======
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# ====== Aura State ======
class AuraState:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.integrity = 100.0
        self.status = "STABLE"

    def degrade(self, amount: float):
        self.integrity = max(0.0, self.integrity - amount)
        if self.integrity <= 0:
            self.status = "COLLAPSED"

SESSIONS: Dict[str, AuraState] = {}

# ====== Models ======
class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    session_id: str
    model: str = "gpt-4o-mini"
    messages: List[ChatMessage]

class ChatResponse(BaseModel):
    id: str
    content: str
    integrity: float
    status: str

class ItemPrice(BaseModel):
    buy_price: float
    sell_price: float
    margin_pct: int

# ====== Item Pricing ======
_SEED_PRICES = [
    ("Gallente Frigate", 1700.00, 4539.74, 167),
    ("Connections", 3999.00, 10034.40, 150),
    ("Acceleration Control", 1100.00, 2657.06, 141),
    ("Small Artillery Battery", 1101000.00, 2645772.43, 140),
    ("Rapid Light Missile Launcher I Blueprint", 90000.00, 200038.93, 122),
    ("Gravid Small Proton Smartbomb Mutaplasmid", 5000.00, 10474.75, 109),
    ("Large Warhead Rigor Catalyst I", 4930000.00, 8520432.21, 72),
    ("Antimatter Charge S Blueprint", 95000.00, 162099.72, 70),
    ("Zainou 'Gnome' Shield Emission Systems SE-803", 1087000.00, 1821589.36, 67),
    ("Small Algid Hybrid Administrations Unit I", 349800.00, 558643.90, 59),
    ("Mjolnir Auto-Targeting Cruise Missile I", 258.50, 408.97, 58),
    ("Bouncer I", 153500.00, 242325.02, 57),
    ("Carbon", 154.30, 242.10, 56),
    ("Blood Raider Limited Ballistic Control", 58190.00, 84446.74, 45),
    ("720mm Prototype Siege Cannon", 72080.00, 102943.68, 42),
    ("Praxis GalNet StreamCast Unit SKIN", 5584000.00, 7773843.19, 39),
    ("Compressed Brimful Zeolites", 1203.00, 1660.50, 38),
    ("Amarr Shuttle", 14990.00, 19980.36, 33),
    ("True Sansha Thermal Energized Membrane", 75150.00, 100077.68, 33),
    ("Capital Corporate Hangar Bay", 15110000.00, 20027187.68, 32),
    ("Light Armor Maintenance Bot II", 334500.00, 439910.23, 31),
    ("Small Particle Dispersion Projector I", 18000.00, 23611.01, 31),
    ("Spike S", 34.90, 45.19, 29),
    ("Inferno Auto-Targeting Cruise Missile I", 172.50, 222.43, 28),
    ("Scourge Auto-Targeting Cruise Missile I", 225.10, 289.16, 28),
    ("Heron", 599600.00, 768485.71, 28),
    ("Polarized Rocket Launcher", 2589000.00, 3308014.48, 27),
    ("Gravid Modulated Strip Miner Mutaplasmid", 13740000.00, 17539285.71, 27),
    ("Imperial Navy Gamma S", 268900.00, 342250.00, 27),
    ("Unstable Ice Harvester Mutaplasmid", 18350000.00, 23306179.95, 27),
    ("Dread Guristas Crystal Tag", 481400.00, 609478.57, 26),
    ("Ogre I", 127600.00, 161535.71, 26),
    ("Incursus", 164100.00, 206853.41, 26),
    ("Stasis Webification Probe", 89960.00, 112945.71, 25),
    ("Guidance Disruptor II", 780100.00, 970371.43, 24),
    ("Cheetah", 15680000.00, 19491249.56, 24),
    ("Compact Conductors", 107300.00, 133222.14, 24),
    ("Medium Micro Jump Drive", 600700.00, 740610.71, 23),
    ("Carbonized Lead M", 7.27, 8.95, 23),
    ("Bomb Launcher I", 2284000.00, 2803285.71, 22),
    ("Guristas Nova Heavy Missile", 510.80, 626.29, 22),
    ("Compressed Glare Crust", 201600.00, 246778.57, 22),
    ("Zainou 'Gypsy' CPU Management EE-601", 548800.00, 671263.25, 22),
    ("Small Hybrid Collision Accelerator I", 479800.00, 585739.78, 22),
    ("Large Trimark Armor Pump I", 6147000.00, 7482071.43, 21),
    ("Hemorphite", 1297.00, 1575.50, 21),
    ("Nova Rage Rocket", 42.08, 50.96, 21),
    ("Synth Crash Booster", 2100000.00, 2537714.29, 20),
    ("Hydromagnetic Physics", 1811000.00, 2187166.16, 20),
    ("Gravid 1MN Afterburner Mutaplasmid", 1590000.00, 1919184.68, 20),
    ("Unstable Gas Cloud Scoop Mutaplasmid", 3761000.00, 4525392.86, 20),
    ("Einherji I", 5000000.00, 6005675.64, 20),
    ("Compressed Mordunium III-Grade", 15.41, 18.46, 19),
    ("Missile Guidance Enhancer I", 25000.00, 29926.08, 19),
    ("Pithum C-Type Medium Remote Shield Booster", 18930000.00, 22657857.14, 19),
    ("Enduring Conductors", 23390.00, 27986.43, 19),
    ("True Sansha Kinetic Energized Membrane", 70210.00, 83948.81, 19),
    ("Caldari Navy Nova Heavy Missile", 1119.00, 1337.79, 19),
    ("Compressed Arkonor", 3800.00, 4524.93, 19),
    ("Medium Ancillary Current Router I", 2900000.00, 3444785.71, 18),
    ("Centii A-Type Small Remote Capacitor Transmitter", 152400.00, 180669.00, 18),
    ("Scan Resolution Script", 13220.00, 15613.57, 18),
    ("Fedo", 1497000.00, 1767535.90, 18),
    ("Small Bay Loading Accelerator II", 3416000.00, 4032250.00, 18),
    ("Scourge Heavy Assault Missile", 61.00, 71.98, 17),
    ("Unstable Large Armor Plate Mutaplasmid", 99970000.00, 117801490.28, 17),
    ("Corelum B-Type Thermal Energized Membrane", 9790000.00, 11479521.77, 17),
    ("Medium Drone Speed Augmentor II", 12710000.00, 14896304.90, 17),
    ("Mjolnir Auto-Targeting Light Missile I", 25.98, 30.39, 16),
    ("Siege Module II", 133400000.00, 155551399.38, 16),
    ("Corelum A-Type Thermal Energized Membrane", 55050000.00, 64125988.09, 16),
    ("SCARAB Breacher Pod S", 55200.00, 64300.00, 16),
    ("Graphene Nanoribbons", 32000.00, 37191.43, 16),
    ("Capital Capacitor Battery", 12770000.00, 14751039.50, 15),
    ("SCARAB Breacher Pod M", 100300.00, 115457.14, 15),
    ("Inferno Auto-Targeting Heavy Missile I", 45.00, 51.51, 14),
    ("Caldari Navy EM Shield Amplifier", 11430000.00, 13081916.84, 14),
    ("Station Container", 22750.00, 25964.29, 14),
    ("Medium Auxiliary Nano Pump II", 17690000.00, 20185000.00, 14),
    ("Scorch Bomb", 1699000.00, 1938536.00, 14),
    ("Gravimetric-FTL Interlink Communicator", 99970000.00, 113963166.10, 13),
    ("Precise Electronics", 199.70, 227.43, 13),
    ("Heavy Missile Launcher II", 1188000.00, 1352285.71, 13),
    ("Medium Projectile Ambit Extension II", 7690000.00, 8746835.89, 13),
    ("Small Kinetic Shield Reinforcer II", 1593000.00, 1811139.57, 13),
    ("Torrent", 219400000.00, 249414979.26, 13),
    ("Republic Fleet Small Shield Extender", 2480000.00, 2812742.13, 13),
    ("Entosis Link II", 168100000.00, 190460682.71, 13),
    ("Compressed Kernite", 182.90, 207.15, 13),
    ("Catalyst", 979700.00, 1109057.14, 13),
    ("Medium Explosive Armor Reinforcer II", 11200000.00, 12675736.52, 13),
    ("Large Polycarbon Engine Housing II", 14110000.00, 15966219.41, 13),
    ("Decayed 10MN Afterburner Mutaplasmid", 1364000.00, 1543094.23, 13),
    ("High-grade Hydra Beta", 344800000.00, 389834915.95, 13),
    ("Compressed Pyroxeres", 30.54, 34.53, 13),
    ("Zainou 'Gypsy' CPU Management EE-602", 5681000.00, 6416206.84, 12),
    ("Mjolnir Heavy Assault Missile", 91.00, 102.72, 12),
    ("Griffin Navy Issue", 8967000.00, 10119053.06, 12),
    ("Mobile Medium Warp Disruptor I", 4494000.00, 5070912.60, 12),
    ("Kerr Sequencer", 116.60, 131.55, 12),
]

ITEM_PRICES: Dict[str, ItemPrice] = {
    name: ItemPrice(buy_price=buy, sell_price=sell, margin_pct=margin)
    for name, buy, sell, margin in _SEED_PRICES
}

# ====== App ======
app = FastAPI(title="Aura Proxy")

@app.post("/v1/guard/chat", response_model=ChatResponse)
async def guard_chat(req: ChatRequest):
    if req.session_id not in SESSIONS:
        SESSIONS[req.session_id] = AuraState(req.session_id)

    state = SESSIONS[req.session_id]
    if state.status == "COLLAPSED":
        raise HTTPException(403, "Session collapsed")

    stress = random.uniform(1, 4)
    state.degrade(stress)

    result = client.chat.completions.create(
        model=req.model,
        messages=[m.model_dump() for m in req.messages]
    )

    return ChatResponse(
        id=str(uuid.uuid4()),
        content=result.choices[0].message.content,
        integrity=state.integrity,
        status=state.status
    )

@app.get("/health")
def health():
    return {"ok": True}

# ====== Pricing Endpoints ======

@app.get("/v1/prices")
def list_prices():
    return {name: price.model_dump() for name, price in ITEM_PRICES.items()}

@app.get("/v1/prices/{item_name}")
def get_price(item_name: str):
    if item_name not in ITEM_PRICES:
        raise HTTPException(404, f"Item '{item_name}' not found")
    return ITEM_PRICES[item_name].model_dump()

@app.put("/v1/prices/{item_name}")
def update_price(item_name: str, price: ItemPrice):
    ITEM_PRICES[item_name] = price
    return ITEM_PRICES[item_name].model_dump()

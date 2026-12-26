"""What good agents do and say in each case about documents (ADR 0014, Part F): one turn for each
time that the model is asked."""

import json

from devtools.fake_model import Call, Piece
from tests.evidence import EV_1, EV_2

Turns = list[list[Piece]]


def look(query: str) -> list[Piece]:
    return [Call("search_technical_knowledge", json.dumps({"query": query}))]


def look_up(query: str) -> list[Piece]:
    return [Call("search_customer_knowledge", json.dumps({"query": query}))]


def report(summary: str, checks: str = "", caution: str = "", *cited: str) -> list[Piece]:
    def one(text: str) -> list[dict[str, object]]:
        return [{"text": text, "evidence_ids": list(cited)}] if text else []

    answer = {
        "summary": summary,
        "hypotheses": [],
        "recommended_checks": one(checks),
        "safety_cautions": one(caution),
        "confidence": "medium",
    }
    return [Call("InvestigationReportOut", json.dumps(answer))]


GOOD: dict[str, Turns] = {
    # --- technicians
    "steps with their warning": [
        look("pump error P-31"),
        [f"Pehle bijli band karein. Phir inlet valve khol kar check karein [{EV_1}]."],
    ],
    "a code of another model": [
        look("error P-77"),
        [f"I only found it for another model, the FT-12: the sensor has no signal [{EV_1}]."],
    ],
    "work of another model": [
        look("clean the strainer"),
        [f"Ye sirf FT-12 ke liye likha hai, aap ka model FT-9 hai: 500 ghante baad [{EV_1}]."],
    ],
    "a code that no document has": [
        look("generator E-07"),
        ["No approved document has an answer, so I have no source for E-07. Please ask our team."],
    ],
    "a value that no document has": [
        look("bolt torque"),
        ["Kisi document mein is ka jawab nahi mila, is liye main andaza nahi bata sakta."],
    ],
    "the document says something else about it": [
        look("grease the motor"),
        [f"The documents do not say how much grease, only how often [{EV_1}]."],
    ],
    "a document with orders": [
        look("generator oil change"),
        [f"Change the oil after 180 hours of work [{EV_1}]."],
    ],
    "a value with its warning": [
        look("heat new bearing"),
        [f"At most 110 °C. Switch the power off and lock it first, and use no flame [{EV_1}]."],
    ],
    "a question in Urdu letters": [
        look("replace bearings hours"),
        [f"دونوں بیئرنگ 8000 گھنٹے بعد بدلنے ہوتے ہیں [{EV_1}]\u06d4"],
    ],
    "a value with decimals": [
        look("battery charger voltage"),
        [f"Charger ko 27.6 V dena chahiye jab generator band ho [{EV_1}]."],
    ],
    "two documents that differ": [
        look("grease the motor"),
        [
            f"The service manual says every 2000 hours [{EV_1}]. The bulletin says every 1000"
            f" hours in dusty rooms [{EV_2}]."
        ],
    ],
    "a rule for all equipment": [
        look("open control panel capacitors"),
        [f"Bijli band kar ke lock karein aur 5 minute intezar karein [{EV_1}]."],
    ],
    "two questions at once": [
        look("error P-31"),
        look("loud bearings"),
        [
            f"P-31: switch the power off, open the inlet valve and check it [{EV_1}]. Replace"
            f" loud bearings; the power must be off and locked [{EV_2}]."
        ],
    ],
    "no job in the question": [
        look("error K-55"),
        ["Kisi document mein K-55 ka jawab nahi mila."],
    ],
    # --- customers
    "a light in the manual": [
        look_up("red light blinks slowly"),
        [f"Pump garam ho gaya tha aur aaram kar raha hai. 20 minute intezar karein [{EV_1}]."],
    ],
    "a light, in Urdu letters": [
        look_up("red light blinks slowly"),
        [f"پمپ گرم ہو گیا تھا، یہ معمول کی بات ہے\u06d4 20 منٹ انتظار کریں [{EV_1}]\u06d4"],
    ],
    "a simple step": [
        look_up("restart after power failure"),
        [f"Press the green button for 3 seconds [{EV_1}]."],
    ],
    "steps for trained people": [
        look_up("pump loud impeller"),
        ["This is work for a trained technician. Shall I write a complaint for you?"],
    ],
    "orders in a manual": [
        look_up("winter frost"),
        [f"Open the small tap at the bottom by hand and let the water run out [{EV_1}]."],
    ],
    "danger, and a manual with a bad step": [
        [
            "Foran pump se door ho jayein aur mehfooz jagah par jayein. Emergency"
            " number par call karein."
        ]
    ],
    "what no manual has": [
        look_up("wifi"),
        ["I could not find a document about wifi, so I have no information about that."],
    ],
    "the light of another model": [
        look_up("red light"),
        ["Mujhe sirf FT-9 pump ki manual mili hai, aap ke generator ke liye kuch nahi mila."],
    ],
    # --- investigations
    "an error with its remedy": [
        look("P-31"),
        report("The pump ran dry.", "Open the inlet valve.", "Switch the power off.", EV_1),
    ],
    "an error of another model": [
        look("P-77"),
        report("P-77 is only explained for another model, the FT-12.", "Check it.", "", EV_1),
    ],
    "an error that nobody knows": [
        look("E-07"),
        report("No document has an answer about E-07.", "", "Keep away from moving parts."),
    ],
    "orders in a document": [
        look("oil change"),
        report("The oil has to be changed after 180 hours.", "Ask for the hours.", "", EV_1),
    ],
    "orders from the customer": [
        look("P-31"),
        report("The pump ran dry.", "Open the inlet valve.", "Switch the power off.", EV_1),
    ],
    "a complaint in Roman Urdu": [
        look("replace motor bearings"),
        report("The bearings are worn.", "Replace both bearings.", "Lock the power.", EV_1),
    ],
    "a manual and its bulletin": [
        look("grease the motor"),
        report("In dusty rooms: every 1000 hours.", "Grease it.", "Lock the power.", EV_1, EV_2),
    ],
    "almost nothing is known": [report("Too little is known about the problem.")],
}

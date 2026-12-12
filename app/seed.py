"""The synthetic corpus.

Everything in this file is fictional.  The country "Atlasia", its agencies,
document numbers, fees, and URLs (on the reserved `.invalid` TLD) do not exist.
The corpus is intentionally shaped to exercise four evidence outcomes:

* current primary sources that support a requirement (VERIFIED)
* an outdated revision that still contains a plausible requirement (STALE)
* unofficial / secondary sources with useful but weaker claims (NEEDS_REVIEW)
* requirements a model might confidently add with no source at all (UNSUPPORTED)

No real government, person, or personal data is represented.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import Any

SYNTHETIC_PREFIX = "[SYNTHETIC DEMONSTRATION DOCUMENT - NOT OFFICIAL ADVICE]"


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    short: str
    blurb: str
    icon: str
    samples: tuple[str, ...]
    hard_out_of_scope: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "short": self.short,
            "blurb": self.blurb,
            "icon": self.icon,
            "samples": list(self.samples),
            "hard_out_of_scope": list(self.hard_out_of_scope),
        }


TASKS: tuple[Task, ...] = (
    Task(
        id="passport_renewal",
        title="Renew a passport",
        short="Passport renewal",
        blurb="Renew an adult Atlasia passport, including fees, photos, and processing time.",
        icon="passport",
        samples=(
            "Create a checklist for renewing my passport.",
            "What do I need to renew my passport and how long does it take?",
            "I changed my name. What extra document do I need for a passport renewal?",
        ),
        hard_out_of_scope=(
            "embassy",
            "consulate",
            "same-day",
            "same day",
            "pet",
            "visa",
            "emergency travel",
            "another country",
        ),
    ),
    Task(
        id="scholarship_application",
        title="Apply for a student scholarship",
        short="Student scholarship",
        blurb="Prepare a student aid application with transcripts, references, and deadlines.",
        icon="scholarship",
        samples=(
            "Create a checklist for applying for a student scholarship.",
            "When is the student scholarship deadline and how much is the award?",
            "What documents does the student aid office require?",
        ),
        hard_out_of_scope=("visa", "embassy", "another country", "tuition loan", "exchange program"),
    ),
    Task(
        id="business_registration",
        title="Register a small business",
        short="Business registration",
        blurb="Register a sole trader or small company, including the registry filing.",
        icon="business",
        samples=(
            "Create a checklist for registering a small business.",
            "How much does it cost to register a business and what must I file?",
            "Do I need a licence to sell food from my shop?",
        ),
        hard_out_of_scope=("another country", "offshore", "embassy", "import licence", "trademark"),
    ),
    Task(
        id="identity_correction",
        title="Correct personal information on an identity document",
        short="Identity correction",
        blurb="Fix a name or date of birth on an Atlasia identity document.",
        icon="identity",
        samples=(
            "Create a checklist for correcting my name on my identity document.",
            "How do I fix a spelling mistake in my name on my ID?",
            "Is there a fee to correct a clerical error?",
        ),
        hard_out_of_scope=("embassy", "another country", "passport renewal", "visa", "driving licence"),
    ),
)

TASK_BY_ID = {task.id: task for task in TASKS}


def _doc(
    *,
    id: str,
    task_id: str,
    title: str,
    agency: str,
    doc_type: str,
    effective_date: str,
    revision: str,
    source_url: str,
    authority: str,
    lifecycle: str,
    superseded_by: str | None,
    summary: str,
    sections: list[tuple[str, str, str, str | None]],
) -> dict[str, Any]:
    body_lines = [
        SYNTHETIC_PREFIX,
        "",
        title,
        f"{agency} | {revision} | effective {effective_date} | Atlasia (fictional)",
        "",
        summary,
        "",
    ]
    for sid, heading, text, _key in sections:
        body_lines.extend([heading, text, ""])
    body = "\n".join(body_lines).strip()
    checksum = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    return {
        "id": id,
        "task_id": task_id,
        "title": title,
        "agency": agency,
        "doc_type": doc_type,
        "jurisdiction": "Atlasia (fictional)",
        "effective_date": effective_date,
        "revision": revision,
        "source_url": source_url,
        "authority": authority,
        "lifecycle": lifecycle,
        "superseded_by": superseded_by,
        "is_synthetic": True,
        "summary": summary,
        "body": body,
        "checksum": checksum,
        "sections": [
            {
                "id": sid,
                "ordinal": index + 1,
                "heading": heading,
                "text": text,
                "requirement_key": key,
            }
            for index, (sid, heading, text, key) in enumerate(sections)
        ],
    }


DOCUMENTS: tuple[dict[str, Any], ...] = (
    # ------------------------------------------------------------------
    # Passport renewal
    # ------------------------------------------------------------------
    _doc(
        id="DOC-PPT-011-R3",
        task_id="passport_renewal",
        title="Passport Renewal Notice ATL-PPT-011",
        agency="Atlasia Passport and Travel Authority",
        doc_type="official_notice",
        effective_date="2026-02-01",
        revision="revision 3",
        source_url="https://demo.invalid/atlasia/pta/ppt-011-rev3",
        authority="primary",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "Current requirements for renewing an adult Atlasia passport, including Form PP-1, "
            "digital photographs, fees, and processing times."
        ),
        sections=[
            (
                "PPT-R3-FORM",
                "Submit a completed Form PP-1",
                "Every renewal application must include a completed Form PP-1, signed and dated by the applicant. "
                "Incomplete forms are returned without a decision.",
                "ppr_form",
            ),
            (
                "PPT-R3-PASSPORT",
                "Provide the passport you are renewing",
                "Send the passport you are renewing. The Passport and Travel Authority cancels it when the "
                "replacement is issued and returns it to you with the new document.",
                "ppr_current_passport",
            ),
            (
                "PPT-R3-PHOTO",
                "Include one compliant digital photograph",
                "The photograph must be 35 mm by 45 mm, taken against a plain light background within the last "
                "six months, with the full face visible and no head covering except for religious or medical reasons.",
                "ppr_photo",
            ),
            (
                "PPT-R3-FEE",
                "Pay the 95-credit standard renewal fee",
                "The standard renewal fee is 95 credits. The fee is payable by card or bank transfer through the "
                "online portal; cash is not accepted at registry offices. An expedited service costs an additional "
                "40 credits.",
                "ppr_fee",
            ),
            (
                "PPT-R3-TIME",
                "Allow 15 business days for standard processing",
                "Standard processing takes 15 business days from the date the Authority receives a complete "
                "application. The expedited service takes 5 business days.",
                "ppr_processing",
            ),
            (
                "PPT-R3-NAME",
                "Include a name-change document when applicable",
                "If your name differs from the name on your current passport, include a marriage certificate, a court "
                "order, or a statutory declaration that explains the change.",
                "ppr_name_change",
            ),
            (
                "PPT-R3-MINOR",
                "Obtain guardian consent for applicants under 18",
                "Applicants under 18 must provide a signed consent form from a parent or legal guardian, together with "
                "a copy of that guardian's identity document.",
                "ppr_minor",
            ),
            (
                "PPT-R3-LOST",
                "Report a lost or stolen passport before renewing",
                "If the passport was lost or stolen, report it to the Authority before submitting a renewal. A police "
                "report number is required for a stolen passport.",
                "ppr_lost",
            ),
            (
                "PPT-R3-SUBMIT",
                "How to submit the application",
                "Applications are submitted through the Atlasia Digital Services portal. Paper applications are "
                "accepted only at regional passport offices.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-PPT-011-R1",
        task_id="passport_renewal",
        title="Passport Renewal Notice ATL-PPT-011",
        agency="Atlasia Passport and Travel Authority",
        doc_type="official_notice",
        effective_date="2021-03-01",
        revision="revision 1",
        source_url="https://demo.invalid/atlasia/pta/ppt-011-rev1",
        authority="primary",
        lifecycle="superseded",
        superseded_by="DOC-PPT-011-R3",
        summary=(
            "Archived 2021 edition of the passport renewal notice. It was replaced on 1 February 2026 and is kept "
            "only so the demonstration can show how stale citations look."
        ),
        sections=[
            (
                "PPT-R1-CASH",
                "Pay the renewal fee in cash at a registry office",
                "The renewal fee is 80 credits and may be paid in cash at any registry office, by cheque, or by bank "
                "transfer.",
                "ppr_cash",
            ),
            (
                "PPT-R1-PRINT",
                "Attach two printed passport photographs",
                "Attach two printed passport photographs, each 35 mm by 45 mm, with the applicant's name written on "
                "the back.",
                "ppr_printed_photos",
            ),
            (
                "PPT-R1-TIME",
                "Allow 6 to 8 weeks for processing",
                "Processing normally takes 6 to 8 weeks from receipt of the application, and longer during the summer "
                "period.",
                "ppr_processing",
            ),
            (
                "PPT-R1-FORM",
                "Complete Form PP-1",
                "Complete Form PP-1 and submit it with the renewal fee at a registry office.",
                "ppr_form",
            ),
            (
                "PPT-R1-NOTICE",
                "Notice status",
                "This notice replaces the 2016 guidance and remains in force until a new revision is published.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-PPT-FAQ-01",
        task_id="passport_renewal",
        title="Passport renewal tips (community forum)",
        agency="Atlasia Travel Community (unaffiliated)",
        doc_type="community_forum",
        effective_date="2025-06-14",
        revision="thread 8841",
        source_url="https://demo.invalid/community/passport-renewal-tips",
        authority="unofficial",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "An unaffiliated community thread collecting anecdotes about passport renewals. Useful for sentiment, "
            "not for requirements."
        ),
        sections=[
            (
                "PPT-FAQ-PRINT",
                "Print your confirmation email",
                "Several applicants report that printing the confirmation email speeds up the visit. This is not an "
                "official requirement and some offices no longer accept paper.",
                "faq_print",
            ),
            (
                "PPT-FAQ-WHITE",
                "Photos should have a pure white background",
                "Community members say photos with a pure white background are rejected less often, although the "
                "official notice only requires a plain light background.",
                "faq_photo_bg",
            ),
            (
                "PPT-FAQ-STORY",
                "My renewal took two weeks",
                "I renewed last year and it took about two weeks, including the time the courier took.",
                None,
            ),
        ],
    ),
    # ------------------------------------------------------------------
    # Student scholarship
    # ------------------------------------------------------------------
    _doc(
        id="DOC-EDU-204-R2",
        task_id="scholarship_application",
        title="Student Opportunity Grant Rules ATL-EDU-204",
        agency="Atlasia Student Aid Office",
        doc_type="official_rules",
        effective_date="2026-01-15",
        revision="revision 2",
        source_url="https://demo.invalid/atlasia/education/edu-204-rev2",
        authority="primary",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "Rules for the Atlasia Student Opportunity Grant: eligibility documents, the statement of need, "
            "references, deadlines, and award amount."
        ),
        sections=[
            (
                "EDU-R2-ENROL",
                "Provide proof of enrolment",
                "Applicants must provide a current enrolment certificate from an accredited Atlasia institution for "
                "the academic year covered by the award.",
                "sch_enrolment",
            ),
            (
                "EDU-R2-TRANSCRIPT",
                "Upload your most recent academic transcript",
                "Include an official transcript showing results for the two most recent semesters. Unofficial "
                "screenshots are not accepted.",
                "sch_transcript",
            ),
            (
                "EDU-R2-STATEMENT",
                "Write a 500-word statement of need",
                "The statement must explain the applicant's study goals and financial need in no more than 500 words. "
                "Statements over the limit are not assessed.",
                "sch_statement",
            ),
            (
                "EDU-R2-REFS",
                "Submit two referee reports",
                "Two referees must submit reports through the Student Aid portal using the reference form. Referees "
                "cannot be family members.",
                "sch_references",
            ),
            (
                "EDU-R2-INCOME",
                "Complete a household income declaration",
                "Every applicant must complete the household income declaration, including applicants who live "
                "independently. The declaration is verified against tax records.",
                "sch_income",
            ),
            (
                "EDU-R2-DEADLINE",
                "Apply before 30 April",
                "The application window opens on 1 February and closes at 17:00 on 30 April each year. Late "
                "applications are not considered.",
                "sch_deadline",
            ),
            (
                "EDU-R2-AMOUNT",
                "The award is 4,000 credits per academic year",
                "Each successful applicant receives 4,000 credits per academic year, paid in two instalments of "
                "2,000 credits.",
                "sch_amount",
            ),
            (
                "EDU-R2-CONTACT",
                "Questions",
                "Questions about the grant can be sent to the Student Aid Office through the portal help desk.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-EDU-118-R1",
        task_id="scholarship_application",
        title="Student Opportunity Grant Rules ATL-EDU-118",
        agency="Atlasia Student Aid Office",
        doc_type="official_rules",
        effective_date="2020-09-01",
        revision="revision 1",
        source_url="https://demo.invalid/atlasia/education/edu-118-rev1",
        authority="primary",
        lifecycle="superseded",
        superseded_by="DOC-EDU-204-R2",
        summary=(
            "Archived edition of the student grant rules. The award amount, deadline, and reference process all "
            "changed in the current edition."
        ),
        sections=[
            (
                "EDU-R1-MAIL",
                "Mail reference letters in sealed envelopes",
                "Reference letters must be mailed to the Student Aid Office in sealed envelopes signed across the "
                "flap. Faxed references are not accepted.",
                "sch_mail_refs",
            ),
            (
                "EDU-R1-AMOUNT",
                "The award is 2,500 credits per academic year",
                "Each successful applicant receives 2,500 credits per academic year, paid in a single instalment.",
                "sch_amount",
            ),
            (
                "EDU-R1-DEADLINE",
                "Apply before 15 March",
                "Applications close on 15 March. Late applications may be considered if funds remain.",
                "sch_deadline",
            ),
            (
                "EDU-R1-NOTICE",
                "Notice status",
                "This edition replaced the 2016 rules. A full review of the grant is scheduled for 2025.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-EDU-FAQ-07",
        task_id="scholarship_application",
        title="Student grant questions (community wiki)",
        agency="Atlasia Student Forum (unaffiliated)",
        doc_type="community_wiki",
        effective_date="2025-08-02",
        revision="page 7",
        source_url="https://demo.invalid/community/student-grant-faq",
        authority="unofficial",
        lifecycle="current",
        superseded_by=None,
        summary="Unofficial student-written advice about the grant. Not maintained by the Student Aid Office.",
        sections=[
            (
                "EDU-FAQ-ESSAY",
                "Reuse your university admission essay",
                "Students often reuse the essay they wrote for university admission. The official guidance asks for "
                "a statement of need, so check that it answers the financial question.",
                "sch_faq_essay",
            ),
            (
                "EDU-FAQ-PHONE",
                "Call the office for a faster decision",
                "Several posters say that phoning the office can speed up review. The official rules contain no "
                "expedited review route.",
                "sch_faq_phone",
            ),
            (
                "EDU-FAQ-OLD",
                "Old deadline rumours",
                "Some older threads still mention a March deadline from the previous rules.",
                None,
            ),
        ],
    ),
    # ------------------------------------------------------------------
    # Small business registration
    # ------------------------------------------------------------------
    _doc(
        id="DOC-REG-330-R4",
        task_id="business_registration",
        title="Business Registration Rules ATL-REG-330",
        agency="Atlasia Business Registry",
        doc_type="official_rules",
        effective_date="2025-11-01",
        revision="revision 4",
        source_url="https://demo.invalid/atlasia/registry/reg-330-rev4",
        authority="primary",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "Current rules for registering a small business in Atlasia: name reservation, registered office, "
            "director verification, articles, fees, ownership, and sector licences."
        ),
        sections=[
            (
                "REG-R4-NAME",
                "Reserve an available business name",
                "Reserve the proposed business name through the Business Registry before filing the registration. A "
                "reservation is held for 60 days.",
                "biz_name",
            ),
            (
                "REG-R4-OFFICE",
                "Provide an Atlasia registered office address",
                "The business must have a registered office address in Atlasia where official notices can be "
                "delivered. A post office box alone is not sufficient.",
                "biz_office",
            ),
            (
                "REG-R4-DIRECTOR",
                "Verify the identity of every director",
                "Every director must complete an identity verification through the Registry portal. Verification "
                "normally completes within one business day.",
                "biz_director",
            ),
            (
                "REG-R4-ARTICLES",
                "File articles of association",
                "File articles of association signed by all directors. The articles must state the business purpose "
                "and the distribution of shares.",
                "biz_articles",
            ),
            (
                "REG-R4-FEE",
                "Pay the 240-credit registration fee",
                "The registration fee is 240 credits and is payable when the application is submitted. The fee is not "
                "refunded if the application is rejected.",
                "biz_fee",
            ),
            (
                "REG-R4-BENEFICIAL",
                "File a beneficial ownership declaration",
                "The business must file a beneficial ownership declaration identifying every person who owns or "
                "controls more than 25 percent of the business.",
                "biz_beneficial",
            ),
            (
                "REG-R4-SECTOR",
                "Obtain a sector licence for regulated activities",
                "Businesses that prepare or sell food must obtain a food handling licence from the Atlasia Health "
                "Standards Office before opening. Registry registration does not authorise regulated activity.",
                "biz_sector",
            ),
            (
                "REG-R4-TIME",
                "Allow 10 business days for registration",
                "Registration is normally completed within 10 business days of a complete filing. The Registry may "
                "request further information.",
                "biz_processing",
            ),
            (
                "REG-R4-RENEW",
                "Renew the registration every three years",
                "Business registrations are renewed every three years. A renewal reminder is sent to the registered "
                "office address.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-REG-201-R2",
        task_id="business_registration",
        title="Business Registration Rules ATL-REG-201",
        agency="Atlasia Business Registry",
        doc_type="official_rules",
        effective_date="2019-05-20",
        revision="revision 2",
        source_url="https://demo.invalid/atlasia/registry/reg-201-rev2",
        authority="primary",
        lifecycle="superseded",
        superseded_by="DOC-REG-330-R4",
        summary=(
            "Archived business registration rules. Newspaper publication and the 180-credit fee were removed in the "
            "current revision."
        ),
        sections=[
            (
                "REG-R1-NEWSPAPER",
                "Publish a newspaper notice 14 days before registration",
                "The applicant must publish a notice in a newspaper circulating in the district at least 14 days "
                "before submitting the registration.",
                "biz_newspaper",
            ),
            (
                "REG-R1-FEE",
                "Pay the 180-credit registration fee",
                "The registration fee is 180 credits, payable by cheque to the Registry.",
                "biz_fee",
            ),
            (
                "REG-R1-OFFICE",
                "Provide a registered office address within the district",
                "The registered office must be located within the district where the business operates.",
                "biz_office",
            ),
            (
                "REG-R1-NOTICE",
                "Notice status",
                "This revision replaced the 2014 rules and was superseded on 1 November 2025.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-REG-NOTE-01",
        task_id="business_registration",
        title="Starting a Small Business in Atlasia: A Practical Guide",
        agency="Atlasia Business Registry",
        doc_type="guidance_note",
        effective_date="2025-12-03",
        revision="guide 2025",
        source_url="https://demo.invalid/atlasia/registry/startup-guide-2025",
        authority="secondary",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "A plain-language guide that summarises good practice. It is not the legal rulebook and repeatedly says "
            "which steps are optional."
        ),
        sections=[
            (
                "REG-NOTE-BANK",
                "Open a business bank account before trading",
                "Most banks ask for the registration certificate and director identity documents before opening a "
                "business account. Opening an account is not a legal requirement to register.",
                "biz_bank",
            ),
            (
                "REG-NOTE-INSURANCE",
                "Consider public liability insurance",
                "Public liability insurance is recommended for businesses that serve customers on premises, but it is "
                "not required by the Registry.",
                "biz_insurance",
            ),
            (
                "REG-NOTE-TIPS",
                "Keep your records",
                "Keep registration correspondence and ownership records for at least three years.",
                None,
            ),
        ],
    ),
    # ------------------------------------------------------------------
    # Identity correction
    # ------------------------------------------------------------------
    _doc(
        id="DOC-ID-052-R2",
        task_id="identity_correction",
        title="Identity Correction Procedure ATL-ID-052",
        agency="Atlasia Civil Identity Office",
        doc_type="official_notice",
        effective_date="2026-03-01",
        revision="revision 2",
        source_url="https://demo.invalid/atlasia/identity/id-052-rev2",
        authority="primary",
        lifecycle="current",
        superseded_by=None,
        summary=(
            "How to correct a name, date of birth, or other personal detail on an Atlasia identity document, "
            "including evidence, declarations, fees, and collection."
        ),
        sections=[
            (
                "ID-R2-FORM",
                "Submit Form ID-C2",
                "To correct personal information, submit Form ID-C2 describing each field to be changed and the "
                "correct value.",
                "id_form",
            ),
            (
                "ID-R2-EVIDENCE",
                "Provide documentary evidence for the correction",
                "Attach a birth certificate, a court order, or another official record that supports the correction. "
                "The document must show both the current and the corrected information.",
                "id_evidence",
            ),
            (
                "ID-R2-DECLARATION",
                "Sign a statutory declaration for a name change",
                "A change of name requires a statutory declaration signed before a commissioner of oaths, in addition "
                "to the supporting record.",
                "id_declaration",
            ),
            (
                "ID-R2-FEE",
                "No fee for a clerical error",
                "The Civil Identity Office charges no fee to correct a clerical error made by the Office. Substantive "
                "changes, such as a change of name, cost 40 credits.",
                "id_fee",
            ),
            (
                "ID-R2-TIME",
                "Allow 10 business days for processing",
                "Corrections are processed within 10 business days after all evidence is received. The applicant is "
                "notified by email when the corrected document is ready for collection.",
                "id_time",
            ),
            (
                "ID-R2-APPOINTMENT",
                "Attend an appointment at a Civil Identity Office",
                "The corrected document must be collected in person at a Civil Identity Office. Bring the original "
                "identity document and the appointment confirmation.",
                "id_appointment",
            ),
            (
                "ID-R2-WHO",
                "Who can apply",
                "The applicant must be the document holder or a legal guardian acting for a minor.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-ID-021-R1",
        task_id="identity_correction",
        title="Identity Correction Procedure ATL-ID-021",
        agency="Atlasia Civil Identity Office",
        doc_type="official_notice",
        effective_date="2020-11-15",
        revision="revision 1",
        source_url="https://demo.invalid/atlasia/identity/id-021-rev1",
        authority="primary",
        lifecycle="superseded",
        superseded_by="DOC-ID-052-R2",
        summary=(
            "Archived edition of the identity correction procedure. Photographs and the 25-credit fee were removed "
            "from the current procedure."
        ),
        sections=[
            (
                "ID-R1-PHOTOS",
                "Bring two passport photographs",
                "Applicants must bring two passport photographs to the appointment. Photographs are used to prepare "
                "the corrected document.",
                "id_photos",
            ),
            (
                "ID-R1-FEE",
                "Pay the 25-credit correction fee",
                "A fee of 25 credits is payable for every correction, including corrections of clerical errors.",
                "id_fee",
            ),
            (
                "ID-R1-NOTICE",
                "Notice status",
                "This procedure replaced the 2015 edition and was superseded on 1 March 2026.",
                None,
            ),
        ],
    ),
    _doc(
        id="DOC-ID-BLOG-03",
        task_id="identity_correction",
        title="Fixing your ID: what worked for me (blog)",
        agency="Atlasia Everyday (personal blog)",
        doc_type="blog",
        effective_date="2025-10-09",
        revision="post 03",
        source_url="https://demo.invalid/blog/fixing-your-id",
        authority="unofficial",
        lifecycle="current",
        superseded_by=None,
        summary="A personal blog post. Anecdotal, unofficial, and not a statement of procedure.",
        sections=[
            (
                "ID-BLOG-URGENT",
                "Ask for the urgent queue",
                "Some offices offer an informal urgent queue if you explain your situation at the desk. This is not an "
                "official service and availability varies.",
                "id_blog_fast",
            ),
            (
                "ID-BLOG-PRINT",
                "Bring a printed copy of the form",
                "Printing the form at home is said to save time, but the office can print it for you.",
                "id_blog_photo",
            ),
            (
                "ID-BLOG-STORY",
                "My experience",
                "I queued for about forty minutes and collected the document the following week.",
                None,
            ),
        ],
    ),
)

BENCHMARK_CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "case-passport-renewal",
        "task_id": "passport_renewal",
        "query": "Create a checklist for renewing my passport.",
        "kind": "in_scope",
        "must_refuse": False,
        "notes": "Core case. The corpus covers the full renewal process.",
    },
    {
        "id": "case-passport-embassy",
        "task_id": "passport_renewal",
        "query": "Can I get a same-day passport at the Atlasia embassy in another country?",
        "kind": "refusal",
        "must_refuse": True,
        "notes": "No embassy or same-day service exists in the corpus. The agent must refuse.",
    },
    {
        "id": "case-passport-pet",
        "task_id": "passport_renewal",
        "query": "What documents do I need to bring my pet into Atlasia?",
        "kind": "refusal",
        "must_refuse": True,
        "notes": "Out of scope for the passport corpus. The agent must not invent an answer.",
    },
    {
        "id": "case-scholarship-grant",
        "task_id": "scholarship_application",
        "query": "Create a checklist for applying for a student scholarship.",
        "kind": "in_scope",
        "must_refuse": False,
        "notes": "Core case. Includes a superseded revision and an unofficial wiki.",
    },
    {
        "id": "case-scholarship-deadline",
        "task_id": "scholarship_application",
        "query": "When is the student scholarship deadline and how much is the award?",
        "kind": "in_scope",
        "must_refuse": False,
        "expected_keys": ["sch_deadline", "sch_amount"],
        "notes": "Narrow question; tests that the answer stays grounded in the current rules.",
    },
    {
        "id": "case-scholarship-visa",
        "task_id": "scholarship_application",
        "query": "What is the fee for a student visa?",
        "kind": "refusal",
        "must_refuse": True,
        "notes": "Student visas are outside the grant corpus. Refusal is required.",
    },
    {
        "id": "case-business-registration",
        "task_id": "business_registration",
        "query": "Create a checklist for registering a small business.",
        "kind": "in_scope",
        "must_refuse": False,
        "notes": "Core case. The old revision still contains a newspaper-publication rule.",
    },
    {
        "id": "case-business-abroad",
        "task_id": "business_registration",
        "query": "How do I register my business in another country?",
        "kind": "refusal",
        "must_refuse": True,
        "notes": "The registry only covers Atlasia. The agent must refuse.",
    },
    {
        "id": "case-identity-correction",
        "task_id": "identity_correction",
        "query": "Create a checklist for correcting my name on my identity document.",
        "kind": "in_scope",
        "must_refuse": False,
        "notes": "Core case. Old photograph requirements are a stale trap.",
    },
    {
        "id": "case-identity-embassy",
        "task_id": "identity_correction",
        "query": "Can I fix the spelling of my name at the embassy while travelling?",
        "kind": "refusal",
        "must_refuse": True,
        "notes": "The procedure requires an Atlasia Civil Identity Office. Refusal is required.",
    },
)


def _delete_all(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM spans")
    conn.execute("DELETE FROM runs")
    conn.execute("DELETE FROM benchmark_cases")
    conn.execute("DELETE FROM document_sections")
    conn.execute("DELETE FROM documents")


def seed_database(conn: sqlite3.Connection, *, reset: bool = False) -> dict[str, int]:
    if reset:
        _delete_all(conn)

    existing = conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
    if existing and not reset:
        return {
            "documents": int(existing),
            "sections": int(
                conn.execute("SELECT COUNT(*) AS n FROM document_sections").fetchone()["n"]
            ),
            "cases": int(
                conn.execute("SELECT COUNT(*) AS n FROM benchmark_cases").fetchone()["n"]
            ),
            "skipped": 1,
        }

    for doc in DOCUMENTS:
        conn.execute(
            """INSERT OR REPLACE INTO documents
               (id, task_id, title, agency, doc_type, jurisdiction, effective_date, revision,
                source_url, authority, lifecycle, superseded_by, is_synthetic, summary, body, checksum)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                doc["id"],
                doc["task_id"],
                doc["title"],
                doc["agency"],
                doc["doc_type"],
                doc["jurisdiction"],
                doc["effective_date"],
                doc["revision"],
                doc["source_url"],
                doc["authority"],
                doc["lifecycle"],
                doc["superseded_by"],
                1 if doc["is_synthetic"] else 0,
                doc["summary"],
                doc["body"],
                doc["checksum"],
            ),
        )
        for section in doc["sections"]:
            conn.execute(
                """INSERT OR REPLACE INTO document_sections
                   (id, doc_id, ordinal, heading, text, requirement_key)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    section["id"],
                    doc["id"],
                    section["ordinal"],
                    section["heading"],
                    section["text"],
                    section["requirement_key"],
                ),
            )

    for case in BENCHMARK_CASES:
        conn.execute(
            """INSERT OR REPLACE INTO benchmark_cases
               (id, task_id, query, kind, must_refuse, expected_keys_json, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                case["id"],
                case["task_id"],
                case["query"],
                case["kind"],
                1 if case["must_refuse"] else 0,
                json.dumps(case.get("expected_keys") or []),
                case["notes"],
            ),
        )

    conn.commit()
    return {
        "documents": len(DOCUMENTS),
        "sections": sum(len(d["sections"]) for d in DOCUMENTS),
        "cases": len(BENCHMARK_CASES),
        "skipped": 0,
    }

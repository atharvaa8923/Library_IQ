"""Library policy, procedure and FAQ documents stored in MongoDB (knowledge_docs) for RAG.

The rules here are deliberately consistent with the MySQL business logic
(fn_overdue_fine, fn_member_borrow_limit, sp_checkout) so that the assistant's
document answers agree with the data.
"""

KNOWLEDGE_DOCS = [
    {
        "doc_id": "POL-001", "title": "Borrowing and Loan Periods Policy", "doc_type": "policy",
        "department": "Circulation", "version": "3.2", "effective_date": "2025-01-01",
        "tags": ["borrowing", "loans", "renewals", "limits"],
        "body": """Purpose. This policy sets out how members borrow physical items from any branch of the library network.

Loan periods. Books, audiobooks on disc and magazines are issued for 21 days. DVDs are issued for 7 days. Items with high hold demand (more than three holds per copy) are issued as "Quick Reads" for 14 days and cannot be renewed.

Borrowing limits. Adult, Senior and Student members may have up to 30 items on loan at one time. Teen members may borrow up to 15 items and Child members up to 10 items. The limit is checked automatically at checkout; staff cannot override it without a supervisor code.

Renewals. Items may be renewed up to three times, online, by phone or at the desk, provided no other member has placed a hold on the title. Each renewal extends the due date by a further loan period from the date of renewal.

Returns. Items may be returned to any branch or to an after-hours book drop. Items returned to a different branch are transferred back to their owning branch within five working days unless floating collection rules apply.

Account status. Members whose accounts are Suspended or Expired cannot borrow. Accounts are suspended automatically when outstanding charges exceed 25.00."""
    },
    {
        "doc_id": "POL-002", "title": "Fines, Fees and Charges Policy", "doc_type": "policy",
        "department": "Finance", "version": "4.0", "effective_date": "2024-07-01",
        "tags": ["fines", "fees", "overdue", "lost items", "waivers"],
        "body": """Overdue charges. Adult, Teen and Student accounts are charged 0.25 per item per day overdue, up to a maximum of 10.00 per item. Children's and Senior accounts are fine-free for overdue items; this change was introduced in July 2024 to reduce barriers to access.

Lost items. An item that is 45 days overdue is declared lost and the member is charged the replacement cost of the item plus a 5.00 processing fee. If the item is returned in good condition within 6 months, the replacement cost is refunded but the processing fee is retained.

Damaged items. Charges for damaged items are assessed by branch staff according to the extent of damage, up to the full replacement cost.

Waivers. Branch managers may waive charges in cases of hardship, hospitalisation, bereavement, or system error. All waivers must be recorded in the ILS with a reason code. Fine amnesty weeks may be declared by the Library Director, during which overdue charges are waived for any items returned.

Payment. Charges may be paid by card at any branch, online, or at self-service kiosks. Accounts with more than 25.00 outstanding are blocked from borrowing until the balance is reduced below this threshold."""
    },
    {
        "doc_id": "POL-003", "title": "Membership Eligibility and Registration", "doc_type": "policy",
        "department": "Customer Services", "version": "2.1", "effective_date": "2024-01-15",
        "tags": ["membership", "registration", "library card", "eligibility"],
        "body": """Who can join. Membership is free to anyone who lives, works or studies within the library service area. Visitors may obtain a temporary 3-month digital-only card.

Membership categories. Child (under 13), Teen (13 to 17), Adult (18 to 64), Senior (65 and over) and Student (enrolled in full-time education, any age, with proof of enrolment). Child members must be registered by a parent or guardian, who is responsible for the account.

Identification. New members must provide photo identification and proof of address dated within the last three months. Online pre-registration provides immediate access to digital collections; members must visit a branch within 30 days to activate physical borrowing.

Renewal and expiry. Cards are valid for three years and are renewed free of charge. Accounts with no activity for three years are marked Expired and personal data is anonymised after a further two years in line with the Privacy Policy.

Duplicate accounts. Each person may hold only one library account. Staff must search by name, date of birth and email before creating a new account. Duplicate accounts identified by data quality checks are merged, keeping the oldest card number."""
    },
    {
        "doc_id": "POL-004", "title": "Holds and Reservations Procedure", "doc_type": "procedure",
        "department": "Circulation", "version": "1.8", "effective_date": "2025-03-01",
        "tags": ["holds", "reservations", "waiting list", "pickup"],
        "body": """Placing a hold. Members may place up to 15 holds at a time on titles in the catalogue, choosing any branch as the pickup location. Holds are free of charge.

Queue order. Holds are filled in the order they were placed. When a copy becomes available it is routed to the pickup branch and the member is notified by email or SMS.

Pickup window. Items are held on the reservation shelf for 7 days. Uncollected holds expire and pass to the next member in the queue. Members who allow three holds to expire in a 12-month period receive a reminder of the policy.

Purchase triggers. Collection Services monitors the holds-to-copy ratio daily. When a title exceeds 4 holds per copy, an additional copy is ordered, up to a maximum of 1 copy for every 3 holds. E-book licences are purchased when the digital waiting list exceeds 6 holds per licence.

Service standard. The target is that 80 percent of holds are fulfilled within 21 days of request."""
    },
    {
        "doc_id": "POL-005", "title": "Collection Development Policy", "doc_type": "policy",
        "department": "Collection Services", "version": "5.0", "effective_date": "2025-01-01",
        "tags": ["collection", "acquisitions", "budget", "selection"],
        "body": """Principles. The collection reflects the diverse interests of the community, supports lifelong learning, literacy and recreation, and is guided by intellectual freedom principles.

Budget allocation. The annual materials budget is allocated as follows: adult fiction 22 percent, adult non-fiction 20 percent, children's and teen materials 25 percent, digital content (e-books, e-audiobooks, streaming) 28 percent and audiovisual 5 percent. Allocations are reviewed annually using circulation, holds and turnover data from the analytics platform.

Selection criteria. Items are selected on the basis of community demand, holds data, critical reviews, award lists, local relevance, format suitability and cost. Award-winning titles are purchased in at least one copy per region.

Performance measures. Collection Services reviews turnover (checkouts per copy per year) by category. Categories with turnover below 1.0 are reviewed for reduced purchasing; categories with turnover above 6.0 or a holds-per-copy ratio above 4 receive additional budget.

Floating collections. Adult fiction and DVDs float between branches: they remain at the branch where they were returned, which balances stock to demand."""
    },
    {
        "doc_id": "POL-006", "title": "Collection Weeding and Deselection Guidelines", "doc_type": "procedure",
        "department": "Collection Services", "version": "2.0", "effective_date": "2024-05-01",
        "tags": ["weeding", "deselection", "withdrawn", "MUSTIE"],
        "body": """Purpose. Regular weeding keeps the collection attractive, accurate and relevant, and frees shelf space for new material.

Criteria. Staff apply the MUSTIE criteria: Misleading or factually outdated, Ugly or worn beyond repair, Superseded by a newer edition, Trivial, Irrelevant to the community, or available Elsewhere (for example through interlibrary loan or digital format).

Usage thresholds. Non-fiction items with no checkouts in 3 years and fiction items with no checkouts in 2 years are candidates for withdrawal, except local history, award winners and the last copy in the network.

Disposal. Withdrawn items are offered to the Friends of the Library book sale, donated to partner charities, or recycled. Items are marked WITHDRAWN in the ILS and are excluded from availability counts."""
    },
    {
        "doc_id": "POL-007", "title": "Digital Library Services Guide", "doc_type": "faq",
        "department": "Digital Services", "version": "3.4", "effective_date": "2025-06-01",
        "tags": ["ebooks", "audiobooks", "digital", "app", "streaming"],
        "body": """What is available. Members can borrow e-books and e-audiobooks, stream films and music, and access online learning and research databases 24 hours a day using their library card number and PIN.

Digital loan rules. Members may borrow up to 10 digital titles at once and place up to 10 digital holds. Digital loans last 14 or 21 days (member's choice) and return automatically, so there are never overdue charges on digital items.

Devices. The library app is available for iOS and Android, and the digital library can be accessed through any web browser. E-readers are supported via download. Branches offer loanable tablets and Wi-Fi hotspots for members without home internet access, prioritised for branches serving areas with low home connectivity.

Troubleshooting. Most sign-in problems are caused by an expired card or an incorrect PIN. Members can reset their PIN online or at any branch. If a title does not download, members should check storage space and try the web reader.

Usage reporting. Digital usage is reported monthly alongside physical circulation so that the balance of physical and digital spending can be reviewed."""
    },
    {
        "doc_id": "POL-008", "title": "Customer Privacy and Data Protection Policy", "doc_type": "policy",
        "department": "Governance", "version": "2.3", "effective_date": "2024-09-01",
        "tags": ["privacy", "data protection", "confidentiality", "retention"],
        "body": """Confidentiality. The library protects each member's right to privacy. Borrowing records, search histories and use of digital services are confidential and are not disclosed to third parties except where required by law.

Data minimisation. Only personal data needed to deliver services is collected. Loan history is retained against an individual account only while items are on loan or charges are outstanding, unless the member opts in to a reading history feature.

Analytics. Data used for planning and analytics is pseudonymised: card numbers are used as identifiers and names, addresses and contact details are excluded from the analytics warehouse. Aggregate reports never show groups smaller than five people.

AI tools. Analytical assistants used by staff run on library-controlled infrastructure. Member data must not be sent to external AI services.

Retention. Expired account data is anonymised two years after expiry. Feedback comments are retained for three years."""
    },
    {
        "doc_id": "POL-009", "title": "Community Programs and Events Guidelines", "doc_type": "procedure",
        "department": "Community Engagement", "version": "1.6", "effective_date": "2025-02-01",
        "tags": ["programs", "events", "storytime", "workshops", "attendance"],
        "body": """Program categories. The library runs early literacy programs (storytime, rhyme time), children's and teen activities (coding clubs, homework help, summer reading), adult learning (digital skills, job seeking, English conversation), culture and author events, and wellbeing activities.

Planning standards. Programs should achieve an average attendance of at least 70 percent of capacity and an average survey score of 4.0 out of 5 or higher. Programs that fall below 50 percent capacity for three consecutive sessions are reviewed by the branch manager.

Registration. Programs with limited capacity require registration. A waiting list is kept and programs that are consistently oversubscribed should be scheduled more often.

Evaluation. Attendees are invited to complete a short survey after each session. Branch teams review attendance, survey scores and cost per attendee quarterly."""
    },
    {
        "doc_id": "POL-010", "title": "Customer Feedback and Complaints Procedure", "doc_type": "procedure",
        "department": "Customer Services", "version": "2.0", "effective_date": "2024-04-01",
        "tags": ["feedback", "complaints", "response time", "service standards"],
        "body": """Channels. Feedback may be given in person, by email, through the website form, the library app, or via comment cards at branches.

Response standards. All feedback is acknowledged within 2 working days. Complaints receive a full response within 10 working days (240 hours). Urgent safety issues are escalated to the branch manager immediately.

Categorisation. Feedback is tagged by topic: collection, staff, facilities, opening hours, digital services, programs, fines, noise, and accessibility. Topic and sentiment trends are reviewed monthly by the Service Quality Group.

Closing the loop. Branches publish a quarterly "You said, we did" summary describing actions taken in response to feedback."""
    },
    {
        "doc_id": "POL-011", "title": "Accessibility and Inclusion Services", "doc_type": "faq",
        "department": "Customer Services", "version": "1.4", "effective_date": "2024-11-01",
        "tags": ["accessibility", "inclusion", "home delivery", "large print"],
        "body": """Home library service. Members who cannot visit a branch due to age, disability or illness may receive items by home delivery every four weeks, free of charge.

Formats. The library provides large print books, audiobooks, e-books with adjustable text, and DAISY format materials. Branches have magnifiers, adjustable workstations and screen-reading software.

Digital inclusion. Free public computers and Wi-Fi are available at all branches. Branches in areas where more than 15 percent of households lack home internet offer loanable hotspots and weekly digital skills drop-in sessions.

Languages. Collections are provided in the most widely spoken community languages, guided by census data."""
    },
    {
        "doc_id": "POL-012", "title": "Interlibrary Loan Service", "doc_type": "faq",
        "department": "Collection Services", "version": "1.2", "effective_date": "2023-10-01",
        "tags": ["interlibrary loan", "ILL", "requests"],
        "body": """What it is. If an item is not held anywhere in the library network, members may request it from another library system through interlibrary loan (ILL).

Charges and limits. Adult members pay 3.00 per ILL request; requests are free for Students and Seniors. Members may have up to 5 active ILL requests.

Timescales. Most ILL items arrive within 2 to 4 weeks. Loan periods are set by the lending library and renewals are at their discretion.

Purchase instead of borrow. If an ILL request is for an in-print title costing under 30.00, Collection Services may purchase it for the collection instead."""
    },
    {
        "doc_id": "POL-013", "title": "Branch Opening Hours and Facilities Booking", "doc_type": "faq",
        "department": "Facilities", "version": "1.9", "effective_date": "2025-04-01",
        "tags": ["opening hours", "meeting rooms", "study rooms", "facilities"],
        "body": """Opening hours. Central branches open 60 hours a week including Sunday afternoons. Community branches open between 40 and 48 hours a week. Holiday closures are published one month in advance.

Meeting and study rooms. Members can book study rooms for up to 3 hours per day free of charge. Community groups may book meeting rooms; non-profit groups receive a 50 percent discount.

Changes to hours. Proposed changes to opening hours require public consultation and are informed by footfall, circulation by hour and feedback data."""
    },
    {
        "doc_id": "POL-014", "title": "Code of Conduct for Library Users", "doc_type": "policy",
        "department": "Governance", "version": "1.1", "effective_date": "2023-06-01",
        "tags": ["conduct", "behaviour", "noise", "safety"],
        "body": """Expectations. Library spaces are welcoming to everyone. Users are asked to respect others, keep noise to a level appropriate for the area, and use designated quiet zones for silent study.

Unacceptable behaviour. Harassment, threatening behaviour, damage to property, and use of library computers to access illegal content are not permitted.

Consequences. Staff may ask users to leave for the day. Serious or repeated breaches may lead to suspension of library privileges for a set period, reviewed by the branch manager."""
    },
]

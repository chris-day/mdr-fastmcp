"""Reviewed PlantUML for source images that a vision model may skip."""

# These PNGs appear in ISO20022_MDRPart1_CashDepositOrWithdrawalRequest_v1.docx.
# Match the exact image bytes so unrelated documents retain normal vision handling.
CURATED_DIAGRAMS: dict[str, str] = {
    "8db918e794313148ecead0fb9ae6825ecf67b1c04d3c3647b8308a22e104c1f8": """@startuml
title Cash Deposit
actor "Account Owner" as Owner
participant "Cash Sender" as Sender
participant "Cash Receiver" as Receiver
actor "Account Servicer" as Servicer
Sender -> Receiver : Cash
@enduml""",
    "3518943ed7709605d22ae41b6e24b017b4efcc9e03271cfd28801dacf48dbfb9": """@startuml
title Cash Withdrawal
actor "Account Owner" as Owner
participant "Cash Receiver" as Receiver
participant "Cash Sender" as Sender
actor "Account Servicer" as Servicer
Sender -> Receiver : Cash
@enduml""",
}

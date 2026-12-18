"""Which unanswered questions must go to a counsellor: being wrong about these costs money, a deadline or a visa."""
import re

# A wrong answer about these costs money, a deadline or a visa: never from general knowledge.
OFFICIAL = re.compile(r"\b(visas?|residence permit|permits?|embass(y|ies)|consulates?|fees?|tuition|semester contribution|deadlines?|appl(y|ying|ication|ications)|"
                      r"admissions?|admitted|enrol\w*|immatriculation|anmeldung|insurance|blocked account|sperrkonto|aps|taxe?s?|salary|"
                      r"legal|illegal|laws?|allowed|rent|rental|contract|deposit|scholarships?|grants?|certificates?|requirements?|required|"
                      r"numerus|ects|exam (date|registration)|doctor|medicine|medical|sick|pregnan\w*|depress\w*|suicid\w*)\b", re.I)

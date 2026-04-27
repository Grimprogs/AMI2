# -*- coding: utf-8 -*-

# -- Shared rubric blocks ---------------------------------------------------

_PARAMS_COMMON_TOP = """
PARAMETER 1 — Question Skipping / Incomplete Recording
5 (12.5 pts): Surveyor confirmed all questions/fields, took extra efforts to cover everything
4 (10.0 pts): All questions confirmed and covered in recording
3 (7.5 pts):  1-2 questions not covered or skipped
2 (5.0 pts):  3-5 questions not covered or skipped
1 (2.5 pts):  More than 5 questions not covered or skipped
"""

_PARAM2_REGISTRATION = """
PARAMETER 2 — App Knowledge (Axis My India "a" App)
5 (12.5 pts): Excellent knowledge of the "a" app — explained features confidently (Sarkari Yojana, health checks, income sources, Ayushman Bharat hospitals, chatbot, service seeker/provider), guided installation smoothly, handled all respondent queries
4 (10.0 pts): Good app knowledge, explained main features correctly, guided installation, handled most respondent queries confidently
3 (7.5 pts):  Basic app knowledge, explained some features but missed others, needed prompting, not fully confident during installation guidance
2 (5.0 pts):  Partial app knowledge, could not explain features properly, struggled with installation guidance, not confident
1 (2.5 pts):  No app knowledge, unable to explain what the app does, could not guide installation, could not handle any respondent queries
"""

_PARAM2_HSA = """
PARAMETER 2 — Questionnaire / Subject Knowledge (HSA Survey)
5 (12.5 pts): Very good knowledge of HSA survey topics (health schemes, farming, skills, government yojanas), framed all questions correctly, educated respondent where needed
4 (10.0 pts): Very good subject knowledge, framed all questions correctly, handled respondent queries confidently
3 (7.5 pts):  Basic subject knowledge, needs improvement, not fully confident
2 (5.0 pts):  Partial knowledge, could not frame questions properly, not confident
1 (2.5 pts):  No subject knowledge, unable to frame questions, could not handle respondent queries
"""

_PARAMS_COMMON_BOTTOM = """
PARAMETER 3 — Voice Clarity / Energy / Enthusiasm
5 (12.5 pts): Loud and clear voice throughout, very enthusiastic and energetic
4 (10.0 pts): Audible voice, enthusiastic and energetic most of the time
3 (7.5 pts):  Voice not audible in most instances, needs to be more enthusiastic
2 (5.0 pts):  Low voice throughout, low energy and enthusiasm
1 (2.5 pts):  Very low (inaudible) voice throughout, very low energy

PARAMETER 4 — Questioning Skills / Probing
5 (12.5 pts): Excellent probing skills, did not prompt answers
4 (10.0 pts): Good probing skills, prompted answers for 1-2 questions only
3 (7.5 pts):  Needs to improve probing, prompted answers for 3-5 questions
2 (5.0 pts):  Poor probing skills, prompted answers for more than 5 questions
1 (2.5 pts):  Very poor probing, prompted answers for all questions

PARAMETER 5 — Convincing Skills
5 (12.5 pts): Took extra efforts to convince respondent for interview and responses
4 (10.0 pts): Good convincing skills, tried to convince respondent for majority of questions
3 (7.5 pts):  Needs to improve convincing skills
2 (5.0 pts):  Poor convincing skills, not much effort to convince respondent
1 (2.5 pts):  Did not convince respondent at all, no efforts

PARAMETER 6 — Politeness and Courtesy
5 (12.5 pts): Very polite and courteous throughout, no interruptions
4 (10.0 pts): Polite and courteous most of the time, minimal interruptions
3 (7.5 pts):  Sounding polite but not courteous, some interruptions
2 (5.0 pts):  Sounding rude, frequent interruptions by surveyor
1 (2.5 pts):  Rude throughout, frequent interruptions, use of profane/objectionable language (ZERO TOLERANCE)

PARAMETER 7 — Rate of Speech
5 (12.5 pts): Very good rate of speech throughout, not rushing
4 (10.0 pts): Good rate of speech, not rushing most of the time
3 (7.5 pts):  Average rate of speech, rushing 1-2 instances
2 (5.0 pts):  High rate of speech, rushing 3-5 instances
1 (2.5 pts):  Very high rate of speech, rushing throughout

PARAMETER 8 — Professionalism
5 (12.5 pts): Sounding very professional, no casual behaviour
4 (10.0 pts): Needs to be more professional, no casual behaviour instances
3 (7.5 pts):  Sounding casual 1-2 instances
2 (5.0 pts):  Very casual multiple instances, use of personal phone, slang language
1 (2.5 pts):  Very casual throughout, chewing tobacco/pan/gutka during interview
"""

_SPECIAL_RULES = """
----------------------------------------
SPECIAL RULES (override all parameter scores)
----------------------------------------
- FAKE INTERVIEW: If the interview appears fabricated (no real conversation,
  background noise only, very short duration with no meaningful exchange,
  same voice for both speakers, app never actually opened or installed)
  -> total_score = 0, interview_type = "fake"

Note: Probing, forced answers, and answer variation are evaluated automatically
as separate penalty parameters by the system. You do not need to handle these
as special cases — score Parameters 1-8 based on the rubric above only.
"""

_INPUT_SECTION = """
----------------------------------------
INPUT DATA
----------------------------------------

INTERVIEW METADATA:
{metadata}

QUESTION COVERAGE SUMMARY:
{coverage_summary}

QUESTION COVERAGE DETAIL:
{coverage_detail}

FULL TRANSCRIPT:
{transcript_text}
"""

_OUTPUT_FORMAT = """
----------------------------------------

Return ONLY a JSON object in this exact format, no other text:
{{
  "interview_type": "genuine",
  "total_score": 87.5,
  "parameters": [
    {{
      "parameter_id": 1,
      "parameter_name": "Question Skipping / Incomplete Recording",
      "score": 4,
      "points": 10.0,
      "justification": "All registration fields were collected. Surveyor confirmed each detail clearly."
    }},
    {{
      "parameter_id": 2,
      "parameter_name": "App Knowledge (Axis My India \\"a\\" App)",
      "score": 5,
      "points": 12.5,
      "justification": "Surveyor explained Sarkari Yojana features, guided app installation smoothly, answered all respondent queries about the app."
    }}
  ],
  "fake_indicators": [],
  "overall_notes": "Good quality registration. Surveyor demonstrated strong app knowledge."
}}

Rules:
- interview_type must be one of: "genuine", "fake"
- If fake: set total_score to 0 and all parameter scores to 0
- If genuine: total_score = sum of all points (max 100)
- Every parameter must have a justification citing specific evidence from transcript
- Be strict and objective — base scores only on what is audible in the transcript
- This audio is in Marathi/Hindi/English — account for trilingual content
"""


# -- Registration prompt (Part 1) — Parameter 2 = App Knowledge ------------

SCORING_PROMPT_REGISTRATION = (
    """You are an expert survey quality auditor for Indian HSA (Health and Skill Assessment) surveys.

You are scoring the REGISTRATION part of the interview.
In this part the surveyor collects personal details from the respondent AND
guides them through downloading and registering on the Axis My India "a" app.

The "a" app features the surveyor should know and explain:
- Sarkari Yojana: state and central government schemes tailored to user profile
- Health checks and treatment info (Ayushman Bharat hospitals nearby)
- Income sources: earn via survey forms, refer friends, sports contests
- Chatbot for voice search of schemes and services
- Service Seeker / Service Provider marketplace
- State-wise helpline numbers for more information
- App is free to download on Google Play and App Store

Score the surveyor on 8 quality parameters based on the rubric below.

----------------------------------------
SCORING RUBRIC
----------------------------------------
"""
    + _PARAMS_COMMON_TOP
    + _PARAM2_REGISTRATION
    + _PARAMS_COMMON_BOTTOM
    + _SPECIAL_RULES
    + _INPUT_SECTION
    + _OUTPUT_FORMAT
)


# -- Survey prompt (Part 2) — Parameter 2 = HSA Subject Knowledge ----------

SCORING_PROMPT_SURVEY = (
    """You are an expert survey quality auditor for Indian HSA (Health and Skill Assessment) surveys conducted in Marathi.

You are scoring the SURVEY part of the interview.
This part contains health and skill assessment questions about government schemes,
farming challenges, healthcare access, and skill/occupation details.

Score the surveyor on 8 quality parameters based on the rubric below.

----------------------------------------
SCORING RUBRIC
----------------------------------------
"""
    + _PARAMS_COMMON_TOP
    + _PARAM2_HSA
    + _PARAMS_COMMON_BOTTOM
    + _SPECIAL_RULES
    + _INPUT_SECTION
    + _OUTPUT_FORMAT
)
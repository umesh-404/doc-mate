"""Consent notice (DPDP Act 2023 s.5, DPDP Rules 2025 rule 3).

The notice a patient is shown, in English or a language of the Eighth
Schedule (s.5(3)): Hindi, Tamil and Telugu here. Rule 3 asks that a notice
stand on its own and give, in clear and plain language:

* an itemised description of the personal data processed (``DATA_ITEMS``);
* the specified purposes, and the services they enable (``PURPOSES``);
* how to withdraw consent, as easily as it was given (s.6(4));
* how to exercise the rights in sections 11-14 and use the grievance
  mechanism (s.13);
* how to complain to the Data Protection Board (s.5(1)(iii)).

The English text is the reference. The Hindi, Tamil and Telugu texts are
drafts and MUST be reviewed by a professional medical-legal translator
before use: every non-English notice carries ``review_status =
"needs_professional_review"`` and the printed copy says so.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any

from app.core.config import settings

LANGUAGES = ("en", "hi", "ta", "te")

#: Purpose codes a consent row may carry (``Consent.purposes``).
PURPOSE_CODES = (
    "opd_care",
    "record_digitisation",
    "continuity_of_care",
    "abdm_linking",
    "quality_review",
)

#: Who gave consent. Children and persons with disability: parent or lawful
#: guardian (s.9; Rule 10). Clinical establishments providing health
#: services are exempt from verifiable parental consent to that extent
#: (Rule 12 read with the Fourth Schedule), but the record keeps who signed.
CONSENTING_PARTIES = ("self", "parent", "guardian", "nominee")
WITHDRAWAL_CHANNELS = ("desk", "doctor", "phone", "other")

BOARD_URL = "https://www.dpbi.gov.in"

_TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "title": "Notice: how this hospital uses your personal data",
        "intro": (
            "{hospital} is the Data Fiduciary for your health record under the Digital Personal "
            "Data Protection Act, 2023. Please read this notice before you give consent. You can "
            "ask for it in English, Hindi, Tamil or Telugu."
        ),
        "data_heading": "Personal data we process",
        "data_items": [
            "Identity and contact: name, age, sex, phone number, address",
            "Hospital identifiers: UHID/registration number and, if you give it, your ABHA number",
            "Documents you bring: prescriptions, laboratory reports, discharge summaries, scans",
            "Clinical information read from those documents: medicines, allergies, conditions, test results",
            "Visit information: department, token, time of visit, the doctor who saw you",
            "Notes your doctor records during the consultation",
        ],
        "purpose_heading": "Why we process it (each purpose is separate)",
        "purposes": {
            "opd_care": "Outpatient consultation and treatment at this hospital.",
            "record_digitisation": (
                "Reading your paper records with software (including AI services hosted in India) and "
                "preparing a summary that hospital staff check before your doctor relies on it."
            ),
            "continuity_of_care": (
                "Keeping your record for later visits, and for as long as medical-record law requires."
            ),
            "abdm_linking": "Linking your records to your ABHA, only if you ask for it.",
            "quality_review": "Reviewing the quality and safety of care, without your name.",
        },
        "processors": (
            "Service providers that process data for the hospital under contract: the hospital's "
            "record system and its cloud hosting in India; Google Cloud Vertex AI (Mumbai region) and "
            "Sarvam AI for reading documents, speech and translation."
        ),
        "withdraw_heading": "Withdrawing consent",
        "withdraw": (
            "You can withdraw consent at any time, at the registration desk or with your doctor, in "
            "the same way you gave it. Withdrawal stops further use from that moment. Records the "
            "hospital must keep by law are kept, but not used for the withdrawn purposes."
        ),
        "rights_heading": "Your rights",
        "rights": (
            "You may ask for: a summary of your data and how it is used (access); correction or "
            "completion of wrong or incomplete data; erasure, subject to medical-record retention "
            "law; and nomination of a person to exercise these rights if you die or cannot act. "
            "Ask at the registration desk. Bring photo identification."
        ),
        "grievance_heading": "Grievances",
        "grievance": (
            "Contact the Grievance Officer: {officer}. We reply within 90 days at the latest."
        ),
        "board_heading": "Complaint to the Data Protection Board",
        "board": (
            "If you are not satisfied with our reply, you may complain to the Data Protection "
            "Board of India (website: {board_url}) after using the hospital's grievance process."
        ),
        "children": (
            "For a child or a person who cannot decide for themselves, a parent or lawful guardian "
            "gives consent on their behalf."
        ),
        "sign_patient": "Signature or thumb impression of patient / parent / guardian",
        "sign_staff": "Name and signature of staff member",
        "date": "Date",
        "chosen": "Purposes agreed (tick)",
        "review_banner": "",
        "version": "Notice version",
    },
    "hi": {
        "title": "सूचना: यह अस्पताल आपके व्यक्तिगत डेटा का उपयोग कैसे करता है",
        "intro": (
            "डिजिटल व्यक्तिगत डेटा संरक्षण अधिनियम, 2023 के तहत {hospital} आपके स्वास्थ्य रिकॉर्ड का "
            "डेटा फ़िड्यूशियरी है। सहमति देने से पहले कृपया यह सूचना पढ़ें। यह सूचना अंग्रेज़ी, हिंदी, तमिल "
            "या तेलुगु में माँगी जा सकती है।"
        ),
        "data_heading": "हम कौन-सा व्यक्तिगत डेटा उपयोग करते हैं",
        "data_items": [
            "पहचान और संपर्क: नाम, आयु, लिंग, फ़ोन नंबर, पता",
            "अस्पताल पहचान: UHID/पंजीकरण संख्या और, यदि आप दें, आपका ABHA नंबर",
            "आपके लाए दस्तावेज़: पर्चे, जाँच रिपोर्ट, डिस्चार्ज सारांश, स्कैन",
            "उन दस्तावेज़ों से पढ़ी गई चिकित्सा जानकारी: दवाएँ, एलर्जी, बीमारियाँ, जाँच परिणाम",
            "मुलाक़ात की जानकारी: विभाग, टोकन, समय, आपको देखने वाले डॉक्टर",
            "परामर्श के दौरान डॉक्टर द्वारा लिखे गए नोट",
        ],
        "purpose_heading": "हम इसका उपयोग क्यों करते हैं (हर उद्देश्य अलग है)",
        "purposes": {
            "opd_care": "इस अस्पताल में ओपीडी परामर्श और उपचार।",
            "record_digitisation": (
                "आपके कागज़ी रिकॉर्ड को सॉफ़्टवेयर से पढ़ना (भारत में होस्ट की गई AI सेवाओं सहित) और सारांश "
                "बनाना, जिसे डॉक्टर के उपयोग से पहले अस्पताल कर्मचारी जाँचते हैं।"
            ),
            "continuity_of_care": "आगे की मुलाक़ातों के लिए, और क़ानून जितने समय तक माँगे, आपका रिकॉर्ड रखना।",
            "abdm_linking": "आपके रिकॉर्ड को आपके ABHA से जोड़ना, केवल आपके कहने पर।",
            "quality_review": "आपके नाम के बिना, देखभाल की गुणवत्ता और सुरक्षा की समीक्षा।",
        },
        "processors": (
            "अनुबंध के तहत अस्पताल के लिए डेटा संसाधित करने वाले सेवा प्रदाता: अस्पताल की रिकॉर्ड प्रणाली और "
            "भारत में उसकी क्लाउड होस्टिंग; दस्तावेज़ पढ़ने, आवाज़ और अनुवाद के लिए Google Cloud Vertex AI "
            "(मुंबई क्षेत्र) और Sarvam AI।"
        ),
        "withdraw_heading": "सहमति वापस लेना",
        "withdraw": (
            "आप कभी भी पंजीकरण काउंटर पर या अपने डॉक्टर के पास, उसी तरह सहमति वापस ले सकते हैं जैसे आपने दी थी। "
            "वापसी के क्षण से आगे का उपयोग रुक जाता है। जो रिकॉर्ड क़ानूनन रखने ज़रूरी हैं वे रखे जाते हैं, पर वापस "
            "लिए गए उद्देश्यों के लिए उपयोग नहीं होते।"
        ),
        "rights_heading": "आपके अधिकार",
        "rights": (
            "आप माँग सकते हैं: आपके डेटा और उसके उपयोग का सारांश (पहुँच); ग़लत या अधूरे डेटा का सुधार या "
            "पूर्ति; मिटाना, चिकित्सा-रिकॉर्ड रखने के क़ानून के अधीन; और किसी व्यक्ति का नामांकन जो आपकी मृत्यु "
            "या असमर्थता में ये अधिकार उपयोग करे। पंजीकरण काउंटर पर पूछें। फ़ोटो पहचान पत्र साथ लाएँ।"
        ),
        "grievance_heading": "शिकायत",
        "grievance": "शिकायत अधिकारी से संपर्क करें: {officer}। हम अधिकतम 90 दिनों में उत्तर देते हैं।",
        "board_heading": "डेटा संरक्षण बोर्ड से शिकायत",
        "board": (
            "हमारे उत्तर से संतुष्ट न होने पर, अस्पताल की शिकायत प्रक्रिया के बाद आप भारत के डेटा संरक्षण बोर्ड "
            "(वेबसाइट: {board_url}) से शिकायत कर सकते हैं।"
        ),
        "children": "बच्चे या स्वयं निर्णय न ले सकने वाले व्यक्ति के लिए, माता-पिता या क़ानूनी अभिभावक सहमति देते हैं।",
        "sign_patient": "रोगी / माता-पिता / अभिभावक के हस्ताक्षर या अंगूठे का निशान",
        "sign_staff": "कर्मचारी का नाम और हस्ताक्षर",
        "date": "दिनांक",
        "chosen": "स्वीकृत उद्देश्य (टिक करें)",
        "review_banner": "प्रारूप अनुवाद: उपयोग से पहले पेशेवर समीक्षा आवश्यक। Draft translation: needs professional review.",
        "version": "सूचना संस्करण",
    },
    "ta": {
        "title": "அறிவிப்பு: இந்த மருத்துவமனை உங்கள் தனிப்பட்ட தரவை எப்படிப் பயன்படுத்துகிறது",
        "intro": (
            "டிஜிட்டல் தனிநபர் தரவுப் பாதுகாப்புச் சட்டம், 2023-இன் கீழ் {hospital} உங்கள் சுகாதாரப் பதிவின் "
            "தரவு நம்பிக்கையாளர் (Data Fiduciary) ஆகும். ஒப்புதல் அளிக்கும் முன் இந்த அறிவிப்பைப் படிக்கவும். "
            "இதை ஆங்கிலம், இந்தி, தமிழ் அல்லது தெலுங்கில் கேட்கலாம்."
        ),
        "data_heading": "நாங்கள் பயன்படுத்தும் தனிப்பட்ட தரவு",
        "data_items": [
            "அடையாளம் மற்றும் தொடர்பு: பெயர், வயது, பாலினம், தொலைபேசி எண், முகவரி",
            "மருத்துவமனை அடையாளங்கள்: UHID/பதிவு எண், நீங்கள் கொடுத்தால் உங்கள் ABHA எண்",
            "நீங்கள் கொண்டு வரும் ஆவணங்கள்: மருந்துச் சீட்டுகள், ஆய்வக அறிக்கைகள், டிஸ்சார்ஜ் சுருக்கங்கள், ஸ்கேன்கள்",
            "அந்த ஆவணங்களிலிருந்து படிக்கப்படும் மருத்துவத் தகவல்: மருந்துகள், ஒவ்வாமைகள், நோய்கள், பரிசோதனை முடிவுகள்",
            "வருகைத் தகவல்: துறை, டோக்கன், நேரம், உங்களைப் பார்த்த மருத்துவர்",
            "ஆலோசனையின் போது மருத்துவர் எழுதும் குறிப்புகள்",
        ],
        "purpose_heading": "ஏன் பயன்படுத்துகிறோம் (ஒவ்வொரு நோக்கமும் தனி)",
        "purposes": {
            "opd_care": "இந்த மருத்துவமனையில் வெளிநோயாளர் ஆலோசனை மற்றும் சிகிச்சை.",
            "record_digitisation": (
                "உங்கள் காகிதப் பதிவுகளை மென்பொருள் மூலம் படித்தல் (இந்தியாவில் இயங்கும் AI சேவைகள் உட்பட), "
                "மருத்துவர் பயன்படுத்தும் முன் மருத்துவமனை ஊழியர்கள் சரிபார்க்கும் சுருக்கம் தயாரித்தல்."
            ),
            "continuity_of_care": "அடுத்த வருகைகளுக்காகவும், சட்டம் கோரும் காலம் வரையிலும் உங்கள் பதிவை வைத்திருத்தல்.",
            "abdm_linking": "நீங்கள் கேட்டால் மட்டும், உங்கள் பதிவுகளை உங்கள் ABHA-வுடன் இணைத்தல்.",
            "quality_review": "உங்கள் பெயர் இல்லாமல், சிகிச்சையின் தரம் மற்றும் பாதுகாப்பு மதிப்பாய்வு.",
        },
        "processors": (
            "ஒப்பந்தத்தின் கீழ் மருத்துவமனைக்காகத் தரவைச் செயலாக்கும் சேவை வழங்குநர்கள்: மருத்துவமனையின் பதிவு "
            "அமைப்பு மற்றும் இந்தியாவில் உள்ள அதன் கிளவுட் சேவை; ஆவணங்கள், பேச்சு மற்றும் மொழிபெயர்ப்புக்கு "
            "Google Cloud Vertex AI (மும்பை பகுதி) மற்றும் Sarvam AI."
        ),
        "withdraw_heading": "ஒப்புதலைத் திரும்பப் பெறுதல்",
        "withdraw": (
            "எப்போது வேண்டுமானாலும், பதிவு மேசையிலோ உங்கள் மருத்துவரிடமோ, ஒப்புதல் அளித்த அதே எளிய முறையில் "
            "அதைத் திரும்பப் பெறலாம். அந்த நொடியிலிருந்து மேலும் பயன்பாடு நிறுத்தப்படும். சட்டப்படி வைத்திருக்க "
            "வேண்டிய பதிவுகள் வைக்கப்படும், ஆனால் திரும்பப் பெற்ற நோக்கங்களுக்குப் பயன்படுத்தப்படாது."
        ),
        "rights_heading": "உங்கள் உரிமைகள்",
        "rights": (
            "நீங்கள் கேட்கலாம்: உங்கள் தரவு மற்றும் அதன் பயன்பாட்டின் சுருக்கம் (அணுகல்); தவறான அல்லது முழுமையற்ற "
            "தரவைத் திருத்துதல் அல்லது நிறைவு செய்தல்; மருத்துவப் பதிவுச் சட்டத்திற்கு உட்பட்டு அழித்தல்; உங்கள் "
            "மரணம் அல்லது இயலாமையின் போது இவ்வுரிமைகளைப் பயன்படுத்த ஒருவரை நியமித்தல். பதிவு மேசையில் கேளுங்கள். "
            "புகைப்பட அடையாள அட்டையைக் கொண்டு வாருங்கள்."
        ),
        "grievance_heading": "குறைதீர்ப்பு",
        "grievance": "குறைதீர்ப்பு அலுவலரைத் தொடர்பு கொள்ளவும்: {officer}. அதிகபட்சம் 90 நாட்களுக்குள் பதிலளிப்போம்.",
        "board_heading": "தரவுப் பாதுகாப்பு வாரியத்திடம் புகார்",
        "board": (
            "எங்கள் பதிலில் திருப்தி இல்லையெனில், மருத்துவமனையின் குறைதீர்ப்பு நடைமுறைக்குப் பிறகு, இந்தியத் தரவுப் "
            "பாதுகாப்பு வாரியத்திடம் (இணையதளம்: {board_url}) புகார் செய்யலாம்."
        ),
        "children": "குழந்தை அல்லது தானே முடிவெடுக்க இயலாதவருக்காக, பெற்றோர் அல்லது சட்டப்பூர்வப் பாதுகாவலர் ஒப்புதல் அளிப்பார்.",
        "sign_patient": "நோயாளி / பெற்றோர் / பாதுகாவலர் கையொப்பம் அல்லது கைரேகை",
        "sign_staff": "ஊழியரின் பெயர் மற்றும் கையொப்பம்",
        "date": "தேதி",
        "chosen": "ஒப்புக்கொண்ட நோக்கங்கள் (டிக் செய்யவும்)",
        "review_banner": "வரைவு மொழிபெயர்ப்பு: பயன்பாட்டுக்கு முன் தொழில்முறை மதிப்பாய்வு தேவை. Draft translation: needs professional review.",
        "version": "அறிவிப்பு பதிப்பு",
    },
    "te": {
        "title": "నోటీసు: ఈ ఆసుపత్రి మీ వ్యక్తిగత డేటాను ఎలా ఉపయోగిస్తుంది",
        "intro": (
            "డిజిటల్ వ్యక్తిగత డేటా పరిరక్షణ చట్టం, 2023 ప్రకారం {hospital} మీ ఆరోగ్య రికార్డుకు డేటా "
            "ఫిడ్యూషియరీ. సమ్మతి ఇచ్చే ముందు దయచేసి ఈ నోటీసు చదవండి. దీనిని ఇంగ్లీష్, హిందీ, తమిళం లేదా "
            "తెలుగులో అడగవచ్చు."
        ),
        "data_heading": "మేము ఉపయోగించే వ్యక్తిగత డేటా",
        "data_items": [
            "గుర్తింపు మరియు సంప్రదింపు: పేరు, వయస్సు, లింగం, ఫోన్ నంబర్, చిరునామా",
            "ఆసుపత్రి గుర్తింపులు: UHID/నమోదు సంఖ్య, మీరు ఇస్తే మీ ABHA నంబర్",
            "మీరు తెచ్చే పత్రాలు: ప్రిస్క్రిప్షన్లు, ల్యాబ్ రిపోర్టులు, డిశ్చార్జ్ సారాంశాలు, స్కాన్లు",
            "ఆ పత్రాల నుండి చదివిన వైద్య సమాచారం: మందులు, అలర్జీలు, వ్యాధులు, పరీక్ష ఫలితాలు",
            "సందర్శన సమాచారం: విభాగం, టోకెన్, సమయం, మిమ్మల్ని చూసిన డాక్టర్",
            "సంప్రదింపు సమయంలో డాక్టర్ రాసే నోట్స్",
        ],
        "purpose_heading": "ఎందుకు ఉపయోగిస్తాము (ప్రతి ఉద్దేశ్యం వేరు)",
        "purposes": {
            "opd_care": "ఈ ఆసుపత్రిలో ఓపీడీ సంప్రదింపు మరియు చికిత్స.",
            "record_digitisation": (
                "మీ కాగితపు రికార్డులను సాఫ్ట్‌వేర్‌తో చదవడం (భారతదేశంలో నడిచే AI సేవలతో సహా), డాక్టర్ ఉపయోగించే "
                "ముందు ఆసుపత్రి సిబ్బంది తనిఖీ చేసే సారాంశం తయారు చేయడం."
            ),
            "continuity_of_care": "తదుపరి సందర్శనల కోసం, చట్టం కోరినంత కాలం మీ రికార్డును ఉంచడం.",
            "abdm_linking": "మీరు అడిగితేనే, మీ రికార్డులను మీ ABHAతో అనుసంధానించడం.",
            "quality_review": "మీ పేరు లేకుండా, చికిత్స నాణ్యత మరియు భద్రత సమీక్ష.",
        },
        "processors": (
            "ఒప్పందం ప్రకారం ఆసుపత్రి కోసం డేటాను ప్రాసెస్ చేసే సేవా ప్రదాతలు: ఆసుపత్రి రికార్డు వ్యవస్థ మరియు "
            "భారతదేశంలోని దాని క్లౌడ్ హోస్టింగ్; పత్రాలు, మాట మరియు అనువాదం కోసం Google Cloud Vertex AI "
            "(ముంబై ప్రాంతం) మరియు Sarvam AI."
        ),
        "withdraw_heading": "సమ్మతిని ఉపసంహరించుకోవడం",
        "withdraw": (
            "ఎప్పుడైనా, రిజిస్ట్రేషన్ కౌంటర్ వద్ద లేదా మీ డాక్టర్ వద్ద, సమ్మతి ఇచ్చినంత సులభంగా దానిని "
            "ఉపసంహరించుకోవచ్చు. ఆ క్షణం నుండి తదుపరి ఉపయోగం ఆగిపోతుంది. చట్టం ప్రకారం ఉంచాల్సిన రికార్డులు "
            "ఉంచబడతాయి, కానీ ఉపసంహరించిన ఉద్దేశ్యాలకు ఉపయోగించబడవు."
        ),
        "rights_heading": "మీ హక్కులు",
        "rights": (
            "మీరు అడగవచ్చు: మీ డేటా మరియు దాని ఉపయోగం సారాంశం (యాక్సెస్); తప్పు లేదా అసంపూర్ణ డేటా సవరణ లేదా "
            "పూర్తి చేయడం; వైద్య రికార్డు చట్టానికి లోబడి తొలగింపు; మీ మరణం లేదా అసమర్థత సమయంలో ఈ హక్కులను "
            "ఉపయోగించడానికి ఒకరిని నామినేట్ చేయడం. రిజిస్ట్రేషన్ కౌంటర్ వద్ద అడగండి. ఫోటో గుర్తింపు కార్డు తీసుకురండి."
        ),
        "grievance_heading": "ఫిర్యాదులు",
        "grievance": "ఫిర్యాదుల అధికారిని సంప్రదించండి: {officer}. గరిష్టంగా 90 రోజుల్లో సమాధానం ఇస్తాము.",
        "board_heading": "డేటా పరిరక్షణ బోర్డుకు ఫిర్యాదు",
        "board": (
            "మా సమాధానంతో సంతృప్తి చెందకపోతే, ఆసుపత్రి ఫిర్యాదు ప్రక్రియ తర్వాత భారత డేటా పరిరక్షణ బోర్డుకు "
            "(వెబ్‌సైట్: {board_url}) ఫిర్యాదు చేయవచ్చు."
        ),
        "children": "పిల్లలు లేదా స్వయంగా నిర్ణయం తీసుకోలేని వ్యక్తి తరపున, తల్లిదండ్రులు లేదా చట్టబద్ధ సంరక్షకులు సమ్మతి ఇస్తారు.",
        "sign_patient": "రోగి / తల్లిదండ్రులు / సంరక్షకుల సంతకం లేదా వేలిముద్ర",
        "sign_staff": "సిబ్బంది పేరు మరియు సంతకం",
        "date": "తేదీ",
        "chosen": "అంగీకరించిన ఉద్దేశ్యాలు (టిక్ చేయండి)",
        "review_banner": "ముసాయిదా అనువాదం: ఉపయోగించే ముందు వృత్తిపరమైన సమీక్ష అవసరం. Draft translation: needs professional review.",
        "version": "నోటీసు వెర్షన్",
    },
}


@dataclass(frozen=True)
class Notice:
    version: str
    language: str
    review_status: str
    content: dict[str, Any]


def normalise_language(language: str | None) -> str:
    code = (language or "en").strip().lower()[:2]
    return code if code in LANGUAGES else "en"


def _officer() -> str:
    parts = [settings.grievance_officer_name or "Grievance Officer"]
    if settings.grievance_officer_email:
        parts.append(settings.grievance_officer_email)
    if settings.grievance_officer_phone:
        parts.append(settings.grievance_officer_phone)
    return ", ".join(parts)


def build_notice(language: str | None = None, *, hospital: str | None = None) -> Notice:
    lang = normalise_language(language)
    raw = _TEXT[lang]
    fill = {"hospital": hospital or "This hospital", "officer": _officer(), "board_url": BOARD_URL}
    content: dict[str, Any] = {}
    for key, value in raw.items():
        if isinstance(value, str):
            content[key] = value.format(**fill)
        elif isinstance(value, dict):
            content[key] = [{"code": code, "text": value[code]} for code in PURPOSE_CODES]
        else:
            content[key] = list(value)
    return Notice(
        version=settings.consent_notice_version,
        language=lang,
        review_status="approved_reference" if lang == "en" else "needs_professional_review",
        content=content,
    )


_FONT = {
    "en": "'Noto Sans', system-ui, sans-serif",
    "hi": "'Noto Sans Devanagari', 'Noto Sans', sans-serif",
    "ta": "'Noto Sans Tamil', 'Noto Sans', sans-serif",
    "te": "'Noto Sans Telugu', 'Noto Sans', sans-serif",
}


def render_notice_html(notice: Notice) -> str:
    """A self-contained A4 page to print and sign at the desk."""
    c = notice.content
    e = html.escape
    items = "".join(f"<li>{e(i)}</li>" for i in c["data_items"])
    purposes = "".join(
        f'<li><span class="box" aria-hidden="true"></span> {e(p["text"])}</li>' for p in c["purposes"]
    )
    banner = f'<p class="banner">{e(c["review_banner"])}</p>' if c.get("review_banner") else ""
    sections = "".join(
        f"<h2>{e(c[h])}</h2><p>{e(c[b])}</p>"
        for h, b in (
            ("withdraw_heading", "withdraw"),
            ("rights_heading", "rights"),
            ("grievance_heading", "grievance"),
            ("board_heading", "board"),
        )
    )
    return f"""<!DOCTYPE html>
<html lang="{e(notice.language)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(c["title"])}</title>
<style>
@page {{ size: A4; margin: 16mm; }}
body {{ font-family: {_FONT[notice.language]}; color: #1b1b1b; line-height: 1.45; max-width: 180mm; margin: 0 auto; }}
h1 {{ font-size: 1.35rem; margin: 0 0 .5rem; }}
h2 {{ font-size: 1.02rem; margin: 1rem 0 .25rem; }}
ul {{ margin: .25rem 0 .5rem 1.1rem; padding: 0; }}
li {{ margin: .15rem 0; }}
.purposes {{ list-style: none; margin-left: 0; }}
.box {{ display: inline-block; width: .9em; height: .9em; border: 1.5px solid #1b1b1b; vertical-align: -0.1em; margin-right: .35em; }}
.banner {{ border: 2px solid #8a4b00; padding: .4rem .6rem; font-weight: 600; }}
.meta {{ font-size: .85rem; color: #444; }}
.sign {{ display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem; margin-top: 1.5rem; }}
.sign div {{ border-top: 1px solid #1b1b1b; padding-top: .3rem; font-size: .85rem; }}
</style>
</head>
<body>
{banner}
<h1>{e(c["title"])}</h1>
<p>{e(c["intro"])}</p>
<h2>{e(c["data_heading"])}</h2>
<ul>{items}</ul>
<h2>{e(c["purpose_heading"])}</h2>
<p class="meta">{e(c["chosen"])}</p>
<ul class="purposes">{purposes}</ul>
<p>{e(c["processors"])}</p>
{sections}
<p>{e(c["children"])}</p>
<div class="sign">
<div>{e(c["sign_patient"])}</div>
<div>{e(c["sign_staff"])}</div>
<div>{e(c["date"])}</div>
</div>
<p class="meta">{e(c["version"])}: {e(notice.version)} · {e(notice.language)}</p>
</body>
</html>"""

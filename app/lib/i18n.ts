// ---------------------------------------------------------------------------
// UI translations (FR-28). AI answers are translated by the backend; these
// cover the app's own buttons and labels.
// ---------------------------------------------------------------------------

export type Language = "en" | "hi" | "te";

export const LANGUAGES: { code: Language; label: string; native: string }[] = [
  { code: "en", label: "English", native: "English" },
  { code: "hi", label: "Hindi", native: "हिंदी" },
  { code: "te", label: "Telugu", native: "తెలుగు" },
];

const en = {
  // Header & navigation
  brandName: "Understand",
  brandTagline: "Information for everyone",
  back: "← Back",
  chooseLanguage: "Choose language",

  // Footer
  footerTitle: "Making Information Understandable",
  footerTagline: "Helping people understand what matters.",
  navHome: "Home",
  navMyInfo: "My Information",
  navPlatform: "Platform Information",
  navContact: "Contact",

  // Home
  heroPill: "Making information understandable",
  heroTitle1: "Complex information,",
  heroTitle2: "made simple.",
  heroText:
    "Everyone deserves to understand the information that affects their life. Get clear explanations, understand your options, and discover what you can do next.",
  heroChoose: "Choose how we can help you today.",
  journey1Title: "My Own Information",
  journey1Desc:
    "Have a document, medical report, photo, or text you don't understand? Share it with us and get a simple explanation with helpful next steps.",
  journey1F1: "Upload documents or photos",
  journey1F2: "Understand difficult information",
  journey1F3: "Discover possible next steps",
  journey1Button: "Understand My Information",
  journey2Title: "Information on the Platform",
  journey2Desc:
    "Explore trusted information about healthcare, blood donation, government schemes, and other topics. Ask questions and get clear answers.",
  journey2F1: "Explore trusted information",
  journey2F2: "Choose Patient or Donor",
  journey2F3: "Ask questions in simple language",
  journey2Button: "Explore Information",
  langBoxTitle: "Information should be easy for everyone to understand.",
  langBoxHint:
    "Choose your language with the 🌐 button at the top. Buttons, explanations and answers will use that language.",

  // Shared form text
  chooseFile: "Click to choose a file",
  fileTypes: "PDF, DOCX, TXT, JPG, PNG",
  maxSize: "Maximum file size: 10 MB",
  remove: "Remove",
  privacyTitle: "🔒 Your privacy matters.",
  privacyText:
    "Your document is deleted when you leave this site. It is used only to answer you, is never added to the platform, and is not saved anywhere. It is sent to Google Gemini to create the explanation, so only upload documents you are comfortable sharing.",
  errUnsupported:
    "Unsupported file type. Please upload a PDF, DOCX, TXT, JPG, or PNG file.",
  errTooLarge: "Your file is too large. Please choose a file under 10 MB.",
  errNoText: "No readable text was found in the document.",
  errGeneric: "Something went wrong. Please try again.",
  errCopy: "Unable to copy. Please select the text and copy it manually.",
  copied: "Copied!",
  answerLanguageNote: "Your answer will be in {language}.",
  aiImportant: "Important:",
  aiWarning:
    "AI-generated explanations can contain mistakes. For medical, legal, financial, or other important documents, verify key details with a qualified professional.",

  // My information
  myBadge: "YOUR INFORMATION",
  myTitle: "Let's understand it together.",
  myIntro:
    "Share a document, photograph, or text. We'll help explain complicated information in simple language and identify possible next steps.",
  opt1Label: "Option 1: Type or paste your information",
  opt1Help:
    "Paste a letter, report, notice, message, or any text you want help understanding.",
  opt1Placeholder: "Paste or type your information here...",
  characters: "{count} characters",
  or: "OR",
  opt2Title: "Option 2: Upload a document or photo",
  opt2Help:
    "Choose a medical report, PDF, document, or photograph containing the information you want explained.",
  errEmptyInput: "Please enter some text or upload a document to continue.",
  yourInfo: "Your Information",
  yourInfoReady:
    "Your text is ready. Select the button below to get a simple explanation.",
  copyExtracted: "Copy Extracted Text",
  processing: "Reading your document...",
  extract: "Extract Document Text",
  prepare: "Prepare My Information",
  readyTitle: "Ready to understand your information?",
  readyText:
    "We will explain the text in simple language, highlight key points, give you next steps, and explain important terms.",
  explaining: "Generating your explanation...",
  explainButton: "✨ Explain My Information",
  explanationTitle: "Your Simple Explanation",
  generatedBy: "Generated using Google Gemini",
  copyExplanation: "Copy Explanation",

  // Follow-up chat
  chatTitle: "Ask Follow-Up Questions",
  chatSubtitle: "Ask anything about the information above",
  chatThinking: "Thinking...",
  chatPlaceholder: "Type your question here...",
  chatAsk: "Ask",
  chatDisclaimer:
    "Answers are based on the information above. AI can make mistakes — verify important details.",

  // Platform
  platBadge: "TRUSTED INFORMATION",
  platTitle: "What would you like to know?",
  platIntro:
    "Explore information from our platform, ask questions, and get clear explanations in simple language.",
  whoTitle: "1. Who are you?",
  whoHelp: "Choose the option most relevant to you. You can switch at any time.",
  patient: "Patient",
  patientDesc: "Healthcare information, schemes, and patient support.",
  donor: "Donor",
  donorDesc: "Blood donation, eligibility, and donation preparation.",
  selected: "✓ Selected",
  topicTitle: "2. Choose a topic",
  topicHelp: "Select a topic or ask your own question.",
  topicLabel: "Information category",
  topicPlaceholder: "Choose a topic (optional)",
  topicHealthcare: "Healthcare Information",
  topicSchemes: "Government Health Schemes",
  topicMedicalDocs: "Understanding Medical Documents",
  topicPatientSupport: "Patient Support",
  topicThalassemia: "Thalassemia: Care & Treatment",
  topicBenefits: "Benefits & Concessions",
  topicBloodDonation: "Blood Donation",
  topicEligibility: "Donor Eligibility",
  topicPreparation: "Donation Preparation",
  topicProcess: "Blood Donation Process",
  questionTitle: "3. Ask your question",
  questionLabel: "What would you like to understand?",
  questionPlaceholder: "For example: What are the eligibility requirements?",
  docTitle: "4. Add a document (optional)",
  docHelp:
    "Have a document related to your question? Attach it and we will combine it with trusted platform information.",
  uploadDoc: "Click to upload a document",
  docInUse: "Document in use",
  deleteDoc: "🗑️ Delete my document",
  docDeleted: "Your document and its chat have been deleted.",
  errNeedQuestion: "Please enter a question or upload a document to continue.",
  findAnswer: "Find My Answer",
  findingAnswer: "Finding your answer...",
  answerTitle: "Your Answer",
  answerFor: "For: {role}",
  copyAnswer: "Copy Answer",
  sourcesTitle: "Where this information comes from",
  sourcePage: "page {page}",
  sourceLegend:
    "📄 From your document · 📚 From the platform — each part of the answer shows where it came from.",

  // Contact
  contactBadge: "CONTACT",
  contactTitle: "Get in Touch",
  contactIntro:
    "Have questions about blood donation, patient support, or need help with the platform? Reach out to Blood Warriors.",
  ngoSubtitle: "NGO · Blood Donation & Patient Support",
  contactDescription:
    "Blood Warriors is an NGO working to coordinate blood donation and support patients in need. They connect donors with patients, organize blood donation camps, and provide guidance on eligibility, the donation process, and healthcare resources.",
  email: "Email",
  phone: "Phone",
  website: "Website",
  location: "Location",
  india: "India",
  whenTitle: "When to contact Blood Warriors",
  when1: "You need blood for a patient",
  when2: "You want to donate blood or find a donation camp",
  when3: "You need help understanding healthcare information",
  when4: "You have questions about government health schemes",
  when5: "You want to volunteer or organize a blood donation drive",
  emergencyLabel: "For emergencies:",
  emergencyText:
    "If you have a medical emergency, call 108 (ambulance) or go to your nearest hospital immediately. For health information, call 104.",
};

export type TranslationKey = keyof typeof en;

const hi: Record<TranslationKey, string> = {
  brandName: "समझें",
  brandTagline: "सबके लिए जानकारी",
  back: "← वापस",
  chooseLanguage: "भाषा चुनें",

  footerTitle: "जानकारी को समझने योग्य बनाना",
  footerTagline: "ज़रूरी बातें समझने में लोगों की मदद।",
  navHome: "होम",
  navMyInfo: "मेरी जानकारी",
  navPlatform: "प्लेटफ़ॉर्म की जानकारी",
  navContact: "संपर्क",

  heroPill: "जानकारी को समझने योग्य बनाना",
  heroTitle1: "कठिन जानकारी,",
  heroTitle2: "आसान भाषा में।",
  heroText:
    "हर किसी को अपने जीवन से जुड़ी जानकारी समझने का हक़ है। साफ़ समझ पाएँ, अपने विकल्प जानें, और आगे क्या करना है यह जानें।",
  heroChoose: "चुनें कि आज हम आपकी कैसे मदद करें।",
  journey1Title: "मेरी अपनी जानकारी",
  journey1Desc:
    "कोई दस्तावेज़, मेडिकल रिपोर्ट, फ़ोटो या लिखी बात समझ नहीं आ रही? हमें दिखाएँ और आसान भाषा में समझ व आगे के कदम पाएँ।",
  journey1F1: "दस्तावेज़ या फ़ोटो अपलोड करें",
  journey1F2: "कठिन जानकारी समझें",
  journey1F3: "आगे के कदम जानें",
  journey1Button: "मेरी जानकारी समझें",
  journey2Title: "प्लेटफ़ॉर्म पर जानकारी",
  journey2Desc:
    "स्वास्थ्य, रक्तदान, सरकारी योजनाओं और अन्य विषयों पर भरोसेमंद जानकारी देखें। सवाल पूछें और साफ़ जवाब पाएँ।",
  journey2F1: "भरोसेमंद जानकारी देखें",
  journey2F2: "मरीज़ या रक्तदाता चुनें",
  journey2F3: "आसान भाषा में सवाल पूछें",
  journey2Button: "जानकारी देखें",
  langBoxTitle: "जानकारी हर किसी के लिए समझने में आसान होनी चाहिए।",
  langBoxHint:
    "ऊपर 🌐 बटन से अपनी भाषा चुनें। बटन, समझ और जवाब उसी भाषा में दिखेंगे।",

  chooseFile: "फ़ाइल चुनने के लिए क्लिक करें",
  fileTypes: "PDF, DOCX, TXT, JPG, PNG",
  maxSize: "अधिकतम फ़ाइल आकार: 10 MB",
  remove: "हटाएँ",
  privacyTitle: "🔒 आपकी निजता ज़रूरी है।",
  privacyText:
    "साइट छोड़ते ही आपका दस्तावेज़ मिटा दिया जाता है। इसका उपयोग सिर्फ़ आपको जवाब देने के लिए होता है, यह प्लेटफ़ॉर्म में नहीं जोड़ा जाता और कहीं सेव नहीं होता। समझ बनाने के लिए इसे Google Gemini को भेजा जाता है, इसलिए वही दस्तावेज़ अपलोड करें जिसे साझा करने में आप सहज हों।",
  errUnsupported:
    "यह फ़ाइल प्रकार समर्थित नहीं है। कृपया PDF, DOCX, TXT, JPG या PNG फ़ाइल अपलोड करें।",
  errTooLarge: "फ़ाइल बहुत बड़ी है। कृपया 10 MB से छोटी फ़ाइल चुनें।",
  errNoText: "दस्तावेज़ में पढ़ने योग्य कोई लिखावट नहीं मिली।",
  errGeneric: "कुछ गलत हो गया। कृपया फिर से कोशिश करें।",
  errCopy: "कॉपी नहीं हो सका। कृपया टेक्स्ट चुनकर खुद कॉपी करें।",
  copied: "कॉपी हो गया!",
  answerLanguageNote: "आपका जवाब {language} में होगा।",
  aiImportant: "ज़रूरी:",
  aiWarning:
    "AI से बनी समझ में गलती हो सकती है। मेडिकल, कानूनी, पैसे से जुड़े या अन्य ज़रूरी दस्तावेज़ों की मुख्य बातें किसी योग्य विशेषज्ञ से ज़रूर जाँचें।",

  myBadge: "आपकी जानकारी",
  myTitle: "आइए इसे साथ मिलकर समझें।",
  myIntro:
    "कोई दस्तावेज़, फ़ोटो या टेक्स्ट साझा करें। हम कठिन जानकारी को आसान भाषा में समझाएँगे और आगे के कदम बताएँगे।",
  opt1Label: "विकल्प 1: अपनी जानकारी लिखें या पेस्ट करें",
  opt1Help:
    "कोई पत्र, रिपोर्ट, सूचना, संदेश या कोई भी टेक्स्ट पेस्ट करें जिसे आप समझना चाहते हैं।",
  opt1Placeholder: "अपनी जानकारी यहाँ पेस्ट करें या लिखें...",
  characters: "{count} अक्षर",
  or: "या",
  opt2Title: "विकल्प 2: दस्तावेज़ या फ़ोटो अपलोड करें",
  opt2Help:
    "वह मेडिकल रिपोर्ट, PDF, दस्तावेज़ या फ़ोटो चुनें जिसकी जानकारी आप समझना चाहते हैं।",
  errEmptyInput: "आगे बढ़ने के लिए कुछ टेक्स्ट लिखें या दस्तावेज़ अपलोड करें।",
  yourInfo: "आपकी जानकारी",
  yourInfoReady: "आपका टेक्स्ट तैयार है। आसान समझ पाने के लिए नीचे का बटन दबाएँ।",
  copyExtracted: "निकाला गया टेक्स्ट कॉपी करें",
  processing: "आपका दस्तावेज़ पढ़ा जा रहा है...",
  extract: "दस्तावेज़ का टेक्स्ट निकालें",
  prepare: "मेरी जानकारी तैयार करें",
  readyTitle: "क्या आप अपनी जानकारी समझने के लिए तैयार हैं?",
  readyText:
    "हम टेक्स्ट को आसान भाषा में समझाएँगे, मुख्य बातें बताएँगे, आगे के कदम देंगे और कठिन शब्दों का मतलब बताएँगे।",
  explaining: "आपकी समझ तैयार की जा रही है...",
  explainButton: "✨ मेरी जानकारी समझाएँ",
  explanationTitle: "आपकी आसान समझ",
  generatedBy: "Google Gemini द्वारा बनाया गया",
  copyExplanation: "समझ कॉपी करें",

  chatTitle: "और सवाल पूछें",
  chatSubtitle: "ऊपर दी गई जानकारी के बारे में कुछ भी पूछें",
  chatThinking: "सोच रहे हैं...",
  chatPlaceholder: "अपना सवाल यहाँ लिखें...",
  chatAsk: "पूछें",
  chatDisclaimer:
    "जवाब ऊपर दी गई जानकारी पर आधारित हैं। AI गलती कर सकता है — ज़रूरी बातें जाँच लें।",

  platBadge: "भरोसेमंद जानकारी",
  platTitle: "आप क्या जानना चाहते हैं?",
  platIntro:
    "हमारे प्लेटफ़ॉर्म की जानकारी देखें, सवाल पूछें और आसान भाषा में साफ़ जवाब पाएँ।",
  whoTitle: "1. आप कौन हैं?",
  whoHelp: "जो विकल्प आप पर सबसे ज़्यादा लागू हो उसे चुनें। आप इसे कभी भी बदल सकते हैं।",
  patient: "मरीज़",
  patientDesc: "स्वास्थ्य जानकारी, योजनाएँ और मरीज़ सहायता।",
  donor: "रक्तदाता",
  donorDesc: "रक्तदान, पात्रता और रक्तदान की तैयारी।",
  selected: "✓ चुना गया",
  topicTitle: "2. विषय चुनें",
  topicHelp: "कोई विषय चुनें या अपना सवाल पूछें।",
  topicLabel: "जानकारी की श्रेणी",
  topicPlaceholder: "विषय चुनें (वैकल्पिक)",
  topicHealthcare: "स्वास्थ्य जानकारी",
  topicSchemes: "सरकारी स्वास्थ्य योजनाएँ",
  topicMedicalDocs: "मेडिकल दस्तावेज़ समझना",
  topicPatientSupport: "मरीज़ सहायता",
  topicThalassemia: "थैलेसीमिया: देखभाल और इलाज",
  topicBenefits: "लाभ और रियायतें",
  topicBloodDonation: "रक्तदान",
  topicEligibility: "रक्तदाता की पात्रता",
  topicPreparation: "रक्तदान की तैयारी",
  topicProcess: "रक्तदान की प्रक्रिया",
  questionTitle: "3. अपना सवाल पूछें",
  questionLabel: "आप क्या समझना चाहते हैं?",
  questionPlaceholder: "उदाहरण: रक्तदान के लिए क्या शर्तें हैं?",
  docTitle: "4. दस्तावेज़ जोड़ें (वैकल्पिक)",
  docHelp:
    "क्या आपके सवाल से जुड़ा कोई दस्तावेज़ है? उसे जोड़ें, हम उसे प्लेटफ़ॉर्म की भरोसेमंद जानकारी के साथ मिलाकर जवाब देंगे।",
  uploadDoc: "दस्तावेज़ अपलोड करने के लिए क्लिक करें",
  docInUse: "उपयोग में दस्तावेज़",
  deleteDoc: "🗑️ मेरा दस्तावेज़ मिटाएँ",
  docDeleted: "आपका दस्तावेज़ और उससे जुड़ी बातचीत मिटा दी गई है।",
  errNeedQuestion: "आगे बढ़ने के लिए सवाल लिखें या दस्तावेज़ अपलोड करें।",
  findAnswer: "मेरा जवाब खोजें",
  findingAnswer: "आपका जवाब खोजा जा रहा है...",
  answerTitle: "आपका जवाब",
  answerFor: "किसके लिए: {role}",
  copyAnswer: "जवाब कॉपी करें",
  sourcesTitle: "यह जानकारी कहाँ से है",
  sourcePage: "पृष्ठ {page}",
  sourceLegend:
    "📄 आपके दस्तावेज़ से · 📚 प्लेटफ़ॉर्म से — जवाब का हर हिस्सा बताता है कि वह कहाँ से आया है।",

  contactBadge: "संपर्क",
  contactTitle: "हमसे संपर्क करें",
  contactIntro:
    "रक्तदान, मरीज़ सहायता या प्लेटफ़ॉर्म के बारे में सवाल हैं? Blood Warriors से संपर्क करें।",
  ngoSubtitle: "NGO · रक्तदान और मरीज़ सहायता",
  contactDescription:
    "Blood Warriors एक NGO है जो रक्तदान का समन्वय करता है और ज़रूरतमंद मरीज़ों की मदद करता है। यह रक्तदाताओं को मरीज़ों से जोड़ता है, रक्तदान शिविर लगाता है, और पात्रता, रक्तदान प्रक्रिया व स्वास्थ्य संसाधनों पर मार्गदर्शन देता है।",
  email: "ईमेल",
  phone: "फ़ोन",
  website: "वेबसाइट",
  location: "स्थान",
  india: "भारत",
  whenTitle: "Blood Warriors से कब संपर्क करें",
  when1: "किसी मरीज़ के लिए खून चाहिए",
  when2: "आप रक्तदान करना चाहते हैं या रक्तदान शिविर ढूँढ रहे हैं",
  when3: "स्वास्थ्य जानकारी समझने में मदद चाहिए",
  when4: "सरकारी स्वास्थ्य योजनाओं के बारे में सवाल हैं",
  when5: "आप स्वयंसेवक बनना या रक्तदान अभियान आयोजित करना चाहते हैं",
  emergencyLabel: "आपात स्थिति में:",
  emergencyText:
    "मेडिकल आपात स्थिति में 108 (एम्बुलेंस) पर कॉल करें या तुरंत नज़दीकी अस्पताल जाएँ। स्वास्थ्य जानकारी के लिए 104 पर कॉल करें।",
};

const te: Record<TranslationKey, string> = {
  brandName: "అర్థం చేసుకోండి",
  brandTagline: "అందరికీ సమాచారం",
  back: "← వెనక్కి",
  chooseLanguage: "భాషను ఎంచుకోండి",

  footerTitle: "సమాచారాన్ని అర్థమయ్యేలా చేయడం",
  footerTagline: "ముఖ్యమైన విషయాలను అర్థం చేసుకోవడంలో సహాయం.",
  navHome: "హోమ్",
  navMyInfo: "నా సమాచారం",
  navPlatform: "ప్లాట్‌ఫారమ్ సమాచారం",
  navContact: "సంప్రదించండి",

  heroPill: "సమాచారాన్ని అర్థమయ్యేలా చేయడం",
  heroTitle1: "కష్టమైన సమాచారం,",
  heroTitle2: "సులభంగా.",
  heroText:
    "మీ జీవితాన్ని ప్రభావితం చేసే సమాచారాన్ని అర్థం చేసుకునే హక్కు అందరికీ ఉంది. స్పష్టమైన వివరణలు పొందండి, మీ ఎంపికలను తెలుసుకోండి, తర్వాత ఏమి చేయాలో తెలుసుకోండి.",
  heroChoose: "ఈరోజు మేము మీకు ఎలా సహాయం చేయాలో ఎంచుకోండి.",
  journey1Title: "నా స్వంత సమాచారం",
  journey1Desc:
    "అర్థం కాని పత్రం, మెడికల్ రిపోర్ట్, ఫోటో లేదా వచనం ఉందా? మాతో పంచుకోండి, సులభమైన వివరణ మరియు తదుపరి చర్యలు పొందండి.",
  journey1F1: "పత్రాలు లేదా ఫోటోలు అప్‌లోడ్ చేయండి",
  journey1F2: "కష్టమైన సమాచారాన్ని అర్థం చేసుకోండి",
  journey1F3: "తదుపరి చర్యలు తెలుసుకోండి",
  journey1Button: "నా సమాచారాన్ని అర్థం చేసుకోండి",
  journey2Title: "ప్లాట్‌ఫారమ్‌లోని సమాచారం",
  journey2Desc:
    "ఆరోగ్యం, రక్తదానం, ప్రభుత్వ పథకాలు మరియు ఇతర విషయాలపై నమ్మదగిన సమాచారం చూడండి. ప్రశ్నలు అడగండి, స్పష్టమైన సమాధానాలు పొందండి.",
  journey2F1: "నమ్మదగిన సమాచారం చూడండి",
  journey2F2: "రోగి లేదా దాత ఎంచుకోండి",
  journey2F3: "సులభమైన భాషలో ప్రశ్నలు అడగండి",
  journey2Button: "సమాచారం చూడండి",
  langBoxTitle: "సమాచారం అందరికీ సులభంగా అర్థం కావాలి.",
  langBoxHint:
    "పైన ఉన్న 🌐 బటన్‌తో మీ భాషను ఎంచుకోండి. బటన్లు, వివరణలు మరియు సమాధానాలు ఆ భాషలోనే వస్తాయి.",

  chooseFile: "ఫైల్ ఎంచుకోవడానికి క్లిక్ చేయండి",
  fileTypes: "PDF, DOCX, TXT, JPG, PNG",
  maxSize: "గరిష్ఠ ఫైల్ పరిమాణం: 10 MB",
  remove: "తీసివేయండి",
  privacyTitle: "🔒 మీ గోప్యత ముఖ్యం.",
  privacyText:
    "మీరు ఈ సైట్ వదిలి వెళ్ళగానే మీ పత్రం తొలగించబడుతుంది. ఇది మీకు సమాధానం ఇవ్వడానికి మాత్రమే ఉపయోగించబడుతుంది, ప్లాట్‌ఫారమ్‌కు జోడించబడదు, ఎక్కడా సేవ్ చేయబడదు. వివరణ తయారు చేయడానికి ఇది Google Gemini కి పంపబడుతుంది, కాబట్టి మీరు పంచుకోవడానికి సౌకర్యంగా ఉన్న పత్రాలను మాత్రమే అప్‌లోడ్ చేయండి.",
  errUnsupported:
    "ఈ ఫైల్ రకానికి మద్దతు లేదు. దయచేసి PDF, DOCX, TXT, JPG లేదా PNG ఫైల్ అప్‌లోడ్ చేయండి.",
  errTooLarge: "ఫైల్ చాలా పెద్దది. దయచేసి 10 MB కంటే చిన్న ఫైల్ ఎంచుకోండి.",
  errNoText: "పత్రంలో చదవగలిగే వచనం కనబడలేదు.",
  errGeneric: "ఏదో తప్పు జరిగింది. దయచేసి మళ్ళీ ప్రయత్నించండి.",
  errCopy: "కాపీ చేయలేకపోయాం. దయచేసి వచనాన్ని ఎంచుకుని మీరే కాపీ చేయండి.",
  copied: "కాపీ అయింది!",
  answerLanguageNote: "మీ సమాధానం {language} లో ఉంటుంది.",
  aiImportant: "ముఖ్యం:",
  aiWarning:
    "AI తయారు చేసిన వివరణల్లో తప్పులు ఉండవచ్చు. వైద్య, చట్ట, ఆర్థిక లేదా ఇతర ముఖ్యమైన పత్రాల ముఖ్య వివరాలను అర్హత ఉన్న నిపుణుడితో తప్పకుండా సరిచూసుకోండి.",

  myBadge: "మీ సమాచారం",
  myTitle: "కలిసి అర్థం చేసుకుందాం.",
  myIntro:
    "పత్రం, ఫోటో లేదా వచనం పంచుకోండి. కష్టమైన సమాచారాన్ని సులభమైన భాషలో వివరించి, తదుపరి చర్యలను చెబుతాం.",
  opt1Label: "ఎంపిక 1: మీ సమాచారాన్ని టైప్ చేయండి లేదా పేస్ట్ చేయండి",
  opt1Help:
    "మీరు అర్థం చేసుకోవాలనుకునే లేఖ, రిపోర్ట్, నోటీసు, సందేశం లేదా ఏదైనా వచనం పేస్ట్ చేయండి.",
  opt1Placeholder: "మీ సమాచారాన్ని ఇక్కడ పేస్ట్ చేయండి లేదా టైప్ చేయండి...",
  characters: "{count} అక్షరాలు",
  or: "లేదా",
  opt2Title: "ఎంపిక 2: పత్రం లేదా ఫోటో అప్‌లోడ్ చేయండి",
  opt2Help:
    "మీరు వివరణ కోరుకునే సమాచారం ఉన్న మెడికల్ రిపోర్ట్, PDF, పత్రం లేదా ఫోటో ఎంచుకోండి.",
  errEmptyInput: "కొనసాగడానికి వచనం టైప్ చేయండి లేదా పత్రం అప్‌లోడ్ చేయండి.",
  yourInfo: "మీ సమాచారం",
  yourInfoReady: "మీ వచనం సిద్ధంగా ఉంది. సులభమైన వివరణ కోసం కింది బటన్ నొక్కండి.",
  copyExtracted: "తీసిన వచనాన్ని కాపీ చేయండి",
  processing: "మీ పత్రం చదువుతున్నాం...",
  extract: "పత్రం నుండి వచనం తీయండి",
  prepare: "నా సమాచారాన్ని సిద్ధం చేయండి",
  readyTitle: "మీ సమాచారాన్ని అర్థం చేసుకోవడానికి సిద్ధమా?",
  readyText:
    "వచనాన్ని సులభమైన భాషలో వివరిస్తాం, ముఖ్య విషయాలు చూపిస్తాం, తదుపరి చర్యలు చెబుతాం, కష్టమైన పదాల అర్థం చెబుతాం.",
  explaining: "మీ వివరణ తయారవుతోంది...",
  explainButton: "✨ నా సమాచారాన్ని వివరించండి",
  explanationTitle: "మీ సులభమైన వివరణ",
  generatedBy: "Google Gemini ద్వారా తయారు చేయబడింది",
  copyExplanation: "వివరణ కాపీ చేయండి",

  chatTitle: "మరిన్ని ప్రశ్నలు అడగండి",
  chatSubtitle: "పై సమాచారం గురించి ఏదైనా అడగండి",
  chatThinking: "ఆలోచిస్తున్నాం...",
  chatPlaceholder: "మీ ప్రశ్నను ఇక్కడ టైప్ చేయండి...",
  chatAsk: "అడగండి",
  chatDisclaimer:
    "సమాధానాలు పై సమాచారం ఆధారంగా ఉంటాయి. AI తప్పులు చేయవచ్చు — ముఖ్యమైన వివరాలు సరిచూసుకోండి.",

  platBadge: "నమ్మదగిన సమాచారం",
  platTitle: "మీరు ఏమి తెలుసుకోవాలనుకుంటున్నారు?",
  platIntro:
    "మా ప్లాట్‌ఫారమ్ సమాచారం చూడండి, ప్రశ్నలు అడగండి, సులభమైన భాషలో స్పష్టమైన సమాధానాలు పొందండి.",
  whoTitle: "1. మీరు ఎవరు?",
  whoHelp: "మీకు ఎక్కువగా సరిపోయే ఎంపికను ఎంచుకోండి. ఎప్పుడైనా మార్చుకోవచ్చు.",
  patient: "రోగి",
  patientDesc: "ఆరోగ్య సమాచారం, పథకాలు మరియు రోగి సహాయం.",
  donor: "రక్తదాత",
  donorDesc: "రక్తదానం, అర్హత మరియు రక్తదానానికి సన్నద్ధత.",
  selected: "✓ ఎంచుకోబడింది",
  topicTitle: "2. అంశాన్ని ఎంచుకోండి",
  topicHelp: "ఒక అంశాన్ని ఎంచుకోండి లేదా మీ స్వంత ప్రశ్న అడగండి.",
  topicLabel: "సమాచార విభాగం",
  topicPlaceholder: "అంశాన్ని ఎంచుకోండి (ఐచ్ఛికం)",
  topicHealthcare: "ఆరోగ్య సమాచారం",
  topicSchemes: "ప్రభుత్వ ఆరోగ్య పథకాలు",
  topicMedicalDocs: "వైద్య పత్రాలను అర్థం చేసుకోవడం",
  topicPatientSupport: "రోగి సహాయం",
  topicThalassemia: "థలసేమియా: సంరక్షణ & చికిత్స",
  topicBenefits: "ప్రయోజనాలు & రాయితీలు",
  topicBloodDonation: "రక్తదానం",
  topicEligibility: "రక్తదాత అర్హత",
  topicPreparation: "రక్తదానానికి సన్నద్ధత",
  topicProcess: "రక్తదాన ప్రక్రియ",
  questionTitle: "3. మీ ప్రశ్న అడగండి",
  questionLabel: "మీరు ఏమి అర్థం చేసుకోవాలనుకుంటున్నారు?",
  questionPlaceholder: "ఉదాహరణ: రక్తదానానికి అర్హతలు ఏమిటి?",
  docTitle: "4. పత్రాన్ని జోడించండి (ఐచ్ఛికం)",
  docHelp:
    "మీ ప్రశ్నకు సంబంధించిన పత్రం ఉందా? జోడించండి, దాన్ని ప్లాట్‌ఫారమ్‌లోని నమ్మదగిన సమాచారంతో కలిపి సమాధానం ఇస్తాం.",
  uploadDoc: "పత్రం అప్‌లోడ్ చేయడానికి క్లిక్ చేయండి",
  docInUse: "ఉపయోగంలో ఉన్న పత్రం",
  deleteDoc: "🗑️ నా పత్రాన్ని తొలగించండి",
  docDeleted: "మీ పత్రం మరియు దానికి సంబంధించిన చాట్ తొలగించబడ్డాయి.",
  errNeedQuestion: "కొనసాగడానికి ప్రశ్న టైప్ చేయండి లేదా పత్రం అప్‌లోడ్ చేయండి.",
  findAnswer: "నా సమాధానం కనుగొనండి",
  findingAnswer: "మీ సమాధానం వెతుకుతున్నాం...",
  answerTitle: "మీ సమాధానం",
  answerFor: "ఎవరికి: {role}",
  copyAnswer: "సమాధానం కాపీ చేయండి",
  sourcesTitle: "ఈ సమాచారం ఎక్కడి నుండి వచ్చింది",
  sourcePage: "పేజీ {page}",
  sourceLegend:
    "📄 మీ పత్రం నుండి · 📚 ప్లాట్‌ఫారమ్ నుండి — సమాధానంలోని ప్రతి భాగం ఎక్కడి నుండి వచ్చిందో చూపిస్తుంది.",

  contactBadge: "సంప్రదించండి",
  contactTitle: "మమ్మల్ని సంప్రదించండి",
  contactIntro:
    "రక్తదానం, రోగి సహాయం లేదా ప్లాట్‌ఫారమ్ గురించి ప్రశ్నలు ఉన్నాయా? Blood Warriors ను సంప్రదించండి.",
  ngoSubtitle: "NGO · రక్తదానం & రోగి సహాయం",
  contactDescription:
    "Blood Warriors రక్తదానాన్ని సమన్వయం చేసి, అవసరమైన రోగులకు సహాయం చేసే NGO. ఇది దాతలను రోగులతో కలుపుతుంది, రక్తదాన శిబిరాలు నిర్వహిస్తుంది, అర్హత, రక్తదాన ప్రక్రియ మరియు ఆరోగ్య వనరులపై మార్గదర్శనం ఇస్తుంది.",
  email: "ఈమెయిల్",
  phone: "ఫోన్",
  website: "వెబ్‌సైట్",
  location: "ప్రదేశం",
  india: "భారతదేశం",
  whenTitle: "Blood Warriors ను ఎప్పుడు సంప్రదించాలి",
  when1: "రోగికి రక్తం అవసరమైనప్పుడు",
  when2: "మీరు రక్తదానం చేయాలనుకున్నప్పుడు లేదా రక్తదాన శిబిరం కోసం వెతుకుతున్నప్పుడు",
  when3: "ఆరోగ్య సమాచారం అర్థం చేసుకోవడంలో సహాయం కావాలనుకున్నప్పుడు",
  when4: "ప్రభుత్వ ఆరోగ్య పథకాల గురించి ప్రశ్నలు ఉన్నప్పుడు",
  when5: "మీరు వాలంటీర్‌గా చేరాలనుకున్నప్పుడు లేదా రక్తదాన కార్యక్రమం నిర్వహించాలనుకున్నప్పుడు",
  emergencyLabel: "అత్యవసర పరిస్థితిలో:",
  emergencyText:
    "వైద్య అత్యవసర పరిస్థితిలో 108 (అంబులెన్స్) కు కాల్ చేయండి లేదా వెంటనే దగ్గరలోని ఆసుపత్రికి వెళ్ళండి. ఆరోగ్య సమాచారం కోసం 104 కు కాల్ చేయండి.",
};

export const TRANSLATIONS: Record<Language, Record<TranslationKey, string>> = {
  en,
  hi,
  te,
};

export function translate(
  language: Language,
  key: TranslationKey,
  vars?: Record<string, string | number>,
): string {
  let text = TRANSLATIONS[language]?.[key] ?? en[key];

  if (vars) {
    for (const [name, value] of Object.entries(vars)) {
      text = text.replaceAll(`{${name}}`, String(value));
    }
  }

  return text;
}

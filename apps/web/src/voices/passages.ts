// About a minute of everyday workplace text per language, for voice enrolment.
// The speaker model compares voices, not words, so any natural reading works; these give
// people something comfortable to read aloud. Written with "we" so the grammar does not
// depend on the speaker's gender. Native speakers may want to polish the wording.

export const LANGUAGES = [
  'English',
  'Hindi',
  'Hinglish',
  'Gujarati',
  'Marathi',
  'Tamil',
  'Telugu',
  'Bengali',
  'Other',
] as const

export type Language = (typeof LANGUAGES)[number]

export const PASSAGES: Record<Language, string> = {
  English:
    'Good morning. This recording helps TalkIMS recognise my voice. Every day at our site starts early. ' +
    'The first truck usually arrives before eight, carrying cement bags, steel bars and sand. We check each ' +
    'delivery against the order, count the items, and note anything that is damaged or missing. After that, ' +
    'the whole team meets for ten minutes to plan the day. Some of us work at the store yard, some at the new ' +
    'building, and some in the office. When materials start running low, we raise a request on time so the ' +
    'warehouse can send more. In the afternoon we check leave requests, answer calls from suppliers and update ' +
    'the stock register. Before going home, we lock the store room, switch off the lights and make sure the ' +
    'site is safe for the night. Tomorrow, the same work begins again.',
  Hindi:
    'नमस्ते। यह रिकॉर्डिंग इसलिए है ताकि TalkIMS मेरी आवाज़ पहचान सके। हमारी साइट पर हर दिन सुबह जल्दी काम ' +
    'शुरू होता है। पहला ट्रक आमतौर पर आठ बजे से पहले आ जाता है, जिसमें सीमेंट की बोरियाँ, सरिया और रेत होती ' +
    'है। हम हर डिलीवरी को ऑर्डर से मिलाते हैं, सामान गिनते हैं और जो सामान टूटा या कम हो, उसे लिख लेते हैं। ' +
    'इसके बाद पूरी टीम दस मिनट के लिए मिलती है और दिन का काम तय करती है। कुछ लोग गोदाम में काम करते हैं, कुछ ' +
    'नई इमारत पर और कुछ दफ़्तर में। जब सामान कम होने लगता है, तो हम समय पर माँग भेजते हैं ताकि गोदाम से और ' +
    'सामान आ सके। दोपहर में हम छुट्टी की अर्ज़ियाँ देखते हैं, सप्लायर के फ़ोन का जवाब देते हैं और स्टॉक रजिस्टर ' +
    'भरते हैं। घर जाने से पहले हम स्टोर रूम बंद करते हैं और देखते हैं कि रात के लिए साइट सुरक्षित है।',
  Hinglish:
    'Namaste. Yeh recording isliye hai taaki TalkIMS meri awaaz pehchaan sake. Hamari site par har din subah ' +
    'jaldi kaam shuru hota hai. Pehla truck aam taur par aath baje se pehle aa jaata hai, jismein cement ke ' +
    'bags, steel bars aur sand hoti hai. Hum har delivery ko order se match karte hain, items count karte hain, ' +
    'aur jo cheez damaged ya missing ho, use note kar lete hain. Uske baad poori team das minute ke liye milti ' +
    'hai aur din ka plan banati hai. Kuch log store yard mein kaam karte hain, kuch nayi building par, aur kuch ' +
    'office mein. Jab material kam hone lagta hai, toh hum time par request raise karte hain taaki warehouse se ' +
    'aur stock aa jaaye. Dopahar mein hum leave requests check karte hain, suppliers ke calls attend karte hain ' +
    'aur stock register update karte hain. Ghar jaane se pehle store room lock karte hain aur check karte hain ' +
    'ki site raat ke liye safe hai.',
  Gujarati:
    'નમસ્તે. આ રેકોર્ડિંગ એટલા માટે છે કે TalkIMS મારો અવાજ ઓળખી શકે. અમારી સાઇટ પર દરરોજ સવારે વહેલું કામ ' +
    'શરૂ થાય છે. પહેલો ટ્રક સામાન્ય રીતે આઠ વાગ્યા પહેલાં આવી જાય છે, જેમાં સિમેન્ટની થેલીઓ, સળિયા અને રેતી હોય ' +
    'છે. અમે દરેક ડિલિવરીને ઓર્ડર સાથે મેળવીએ છીએ, માલ ગણીએ છીએ અને જે માલ તૂટેલો કે ઓછો હોય તે નોંધી લઈએ ' +
    'છીએ. પછી આખી ટીમ દસ મિનિટ માટે મળે છે અને દિવસનું કામ નક્કી કરે છે. કેટલાક લોકો ગોડાઉનમાં કામ કરે છે, ' +
    'કેટલાક નવી ઇમારત પર અને કેટલાક ઓફિસમાં. જ્યારે માલ ઓછો થવા લાગે છે, ત્યારે અમે સમયસર માંગણી મોકલીએ ' +
    'છીએ. બપોરે અમે રજાની અરજીઓ જોઈએ છીએ અને સ્ટોક રજિસ્ટર ભરીએ છીએ. સાંજે ઘરે જતાં પહેલાં અમે સ્ટોર રૂમ ' +
    'બંધ કરીએ છીએ અને ખાતરી કરીએ છીએ કે સાઇટ રાત માટે સુરક્ષિત છે.',
  Marathi:
    'नमस्कार. हे रेकॉर्डिंग यासाठी आहे की TalkIMS माझा आवाज ओळखू शकेल. आमच्या साईटवर रोज सकाळी लवकर काम ' +
    'सुरू होते. पहिला ट्रक साधारणपणे आठ वाजण्याआधी येतो, ज्यात सिमेंटच्या गोण्या, सळ्या आणि वाळू असते. आम्ही ' +
    'प्रत्येक डिलिव्हरी ऑर्डरशी जुळवून पाहतो, माल मोजतो आणि जो माल तुटलेला किंवा कमी असेल तो लिहून ठेवतो. ' +
    'त्यानंतर संपूर्ण टीम दहा मिनिटांसाठी भेटते आणि दिवसाचे काम ठरवते. काही लोक गोदामात काम करतात, काही नवीन ' +
    'इमारतीवर आणि काही ऑफिसमध्ये. जेव्हा माल कमी होऊ लागतो, तेव्हा आम्ही वेळेवर मागणी पाठवतो. दुपारी आम्ही ' +
    'रजेचे अर्ज पाहतो आणि स्टॉक रजिस्टर भरतो. संध्याकाळी घरी जाण्याआधी आम्ही स्टोअर रूम बंद करतो आणि साईट ' +
    'रात्रीसाठी सुरक्षित आहे याची खात्री करतो.',
  Tamil:
    'வணக்கம். TalkIMS என் குரலை அடையாளம் காண்பதற்காக இந்தப் பதிவு செய்யப்படுகிறது. எங்கள் தளத்தில் ஒவ்வொரு ' +
    'நாளும் காலையில் சீக்கிரமாக வேலை தொடங்குகிறது. முதல் லாரி பொதுவாக எட்டு மணிக்கு முன்பே வந்துவிடும். அதில் ' +
    'சிமெண்ட் மூட்டைகள், கம்பிகள் மற்றும் மணல் இருக்கும். ஒவ்வொரு டெலிவரியையும் ஆர்டருடன் ஒப்பிட்டுப் ' +
    'பார்க்கிறோம், பொருட்களை எண்ணுகிறோம், சேதமடைந்த அல்லது குறைவான பொருட்களைக் குறித்துக்கொள்கிறோம். அதன் ' +
    'பிறகு குழு முழுவதும் பத்து நிமிடங்கள் கூடி அன்றைய வேலையைத் திட்டமிடுகிறது. சிலர் கிடங்கில் வேலை ' +
    'செய்கிறார்கள், சிலர் புதிய கட்டடத்தில், சிலர் அலுவலகத்தில். பொருட்கள் குறையத் தொடங்கும்போது, நாங்கள் ' +
    'சரியான நேரத்தில் கோரிக்கை அனுப்புகிறோம். மாலையில் வீட்டுக்குச் செல்லும் முன், ஸ்டோர் அறையைப் பூட்டி, ' +
    'இரவுக்குத் தளம் பாதுகாப்பாக இருக்கிறதா என்று பார்க்கிறோம்.',
  Telugu:
    'నమస్కారం. TalkIMS నా గొంతును గుర్తించడానికి ఈ రికార్డింగ్ చేస్తున్నాం. మా సైట్‌లో ప్రతి రోజు ఉదయం ' +
    'తొందరగా పని మొదలవుతుంది. మొదటి లారీ సాధారణంగా ఎనిమిది గంటలకు ముందే వస్తుంది. అందులో సిమెంట్ బస్తాలు, ' +
    'ఇనుప కడ్డీలు, ఇసుక ఉంటాయి. ప్రతి డెలివరీని ఆర్డర్‌తో సరిపోల్చి చూస్తాం, సామాను లెక్కిస్తాం, పాడైన ' +
    'లేదా తక్కువగా ఉన్న సామానును రాసుకుంటాం. ఆ తర్వాత టీమ్ మొత్తం పది నిమిషాలు కలిసి ఆ రోజు పనిని ప్లాన్ ' +
    'చేస్తుంది. కొందరు గోదాములో పని చేస్తారు, కొందరు కొత్త భవనం దగ్గర, కొందరు ఆఫీసులో. సామాను తగ్గడం ' +
    'మొదలైనప్పుడు, సమయానికి అభ్యర్థన పంపిస్తాం. సాయంత్రం ఇంటికి వెళ్ళే ముందు, స్టోర్ గదికి తాళం వేసి, ' +
    'రాత్రికి సైట్ సురక్షితంగా ఉందో లేదో చూస్తాం.',
  Bengali:
    'নমস্কার। TalkIMS যাতে আমার গলা চিনতে পারে, সেই জন্য এই রেকর্ডিং। আমাদের সাইটে প্রতিদিন সকালে ' +
    'তাড়াতাড়ি কাজ শুরু হয়। প্রথম ট্রাক সাধারণত আটটার আগেই চলে আসে, তাতে থাকে সিমেন্টের বস্তা, রড আর ' +
    'বালি। আমরা প্রতিটি ডেলিভারি অর্ডারের সঙ্গে মিলিয়ে দেখি, মাল গুনি, আর যে মাল ভাঙা বা কম, তা লিখে ' +
    'রাখি। তারপর পুরো দল দশ মিনিটের জন্য একসঙ্গে বসে দিনের কাজ ঠিক করে। কেউ গুদামে কাজ করে, কেউ নতুন ' +
    'বিল্ডিংয়ে, আর কেউ অফিসে। মাল কমতে শুরু করলে আমরা সময়মতো চাহিদা পাঠাই। সন্ধ্যায় বাড়ি যাওয়ার আগে ' +
    'আমরা স্টোর রুমে তালা দিই এবং দেখি রাতের জন্য সাইট নিরাপদ কি না।',
  Other:
    'Speak freely for about a minute in your language: introduce yourself, describe your work and what a ' +
    'normal day looks like for you.',
}

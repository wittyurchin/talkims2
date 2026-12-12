// About a minute of everyday workplace text per language, for voice enrolment: a day at a
// carton plant, like the demo company's. The speaker model compares voices, not words, so any
// natural reading works; these give people something comfortable to read aloud. Written with
// "we" so the grammar does not depend on the speaker's gender. Native speakers may want to
// polish the wording.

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
    'Good morning. This recording helps TalkIMS recognise my voice. Every day at our plant starts early. ' +
    'The first truck usually arrives before eight, carrying paper reels, board sheets and drums of ink. We ' +
    'check each delivery against the order, weigh the reels, and note anything that is wet, torn or missing. ' +
    'After that, the whole team meets for ten minutes to plan the day. Some of us run the printing machine, ' +
    'some work on cutting and pasting, and some in the office. When ink or board starts running low, we raise ' +
    'a request on time so the supplier can send more. In the afternoon we pack the finished boxes for ' +
    'dispatch, answer calls from customers and update the stock register. Before going home, we switch off ' +
    'the machines, lock the store room and make sure the plant is safe for the night. Tomorrow, the same ' +
    'work begins again.',
  Hindi:
    'नमस्ते। यह रिकॉर्डिंग इसलिए है ताकि TalkIMS मेरी आवाज़ पहचान सके। हमारे प्लांट में हर दिन सुबह जल्दी काम ' +
    'शुरू होता है। पहला ट्रक आमतौर पर आठ बजे से पहले आ जाता है, जिसमें कागज़ के रील, बोर्ड की शीटें और स्याही के ' +
    'ड्रम होते हैं। हम हर डिलीवरी को ऑर्डर से मिलाते हैं, रील तौलते हैं और जो माल गीला, फटा या कम हो, उसे लिख ' +
    'लेते हैं। इसके बाद पूरी टीम दस मिनट के लिए मिलती है और दिन का काम तय करती है। कुछ लोग प्रिंटिंग मशीन ' +
    'चलाते हैं, कुछ कटिंग और पेस्टिंग पर काम करते हैं और कुछ दफ़्तर में। जब स्याही या बोर्ड कम होने लगता है, तो ' +
    'हम समय पर माँग भेजते हैं ताकि सप्लायर और माल भेज सके। दोपहर में हम तैयार डिब्बे डिस्पैच के लिए पैक करते हैं, ' +
    'ग्राहकों के फ़ोन का जवाब देते हैं और स्टॉक रजिस्टर भरते हैं। घर जाने से पहले हम मशीनें बंद करते हैं, स्टोर रूम ' +
    'पर ताला लगाते हैं और देखते हैं कि रात के लिए प्लांट सुरक्षित है।',
  Hinglish:
    'Namaste. Yeh recording isliye hai taaki TalkIMS meri awaaz pehchaan sake. Hamare plant mein har din ' +
    'subah jaldi kaam shuru hota hai. Pehla truck aam taur par aath baje se pehle aa jaata hai, jismein paper ' +
    'reels, board sheets aur ink ke drums hote hain. Hum har delivery ko order se match karte hain, reels ka ' +
    'weight check karte hain, aur jo maal geela, phata ya missing ho, use note kar lete hain. Uske baad poori ' +
    'team das minute ke liye milti hai aur din ka plan banati hai. Kuch log printing machine chalate hain, ' +
    'kuch cutting aur pasting par kaam karte hain, aur kuch office mein. Jab ink ya board kam hone lagta hai, ' +
    'toh hum time par request raise karte hain taaki supplier aur maal bhej de. Dopahar mein hum ready boxes ' +
    'dispatch ke liye pack karte hain, customers ke calls attend karte hain aur stock register update karte ' +
    'hain. Ghar jaane se pehle machines band karte hain, store room lock karte hain aur check karte hain ki ' +
    'plant raat ke liye safe hai.',
  Gujarati:
    'નમસ્તે. આ રેકોર્ડિંગ એટલા માટે છે કે TalkIMS મારો અવાજ ઓળખી શકે. અમારા પ્લાન્ટમાં દરરોજ સવારે વહેલું કામ ' +
    'શરૂ થાય છે. પહેલો ટ્રક સામાન્ય રીતે આઠ વાગ્યા પહેલાં આવી જાય છે, જેમાં કાગળના રીલ, બોર્ડની શીટ અને શાહીના ' +
    'ડ્રમ હોય છે. અમે દરેક ડિલિવરીને ઓર્ડર સાથે મેળવીએ છીએ, રીલનું વજન કરીએ છીએ અને જે માલ ભીનો, ફાટેલો કે ઓછો ' +
    'હોય તે નોંધી લઈએ છીએ. પછી આખી ટીમ દસ મિનિટ માટે મળે છે અને દિવસનું કામ નક્કી કરે છે. કેટલાક લોકો ' +
    'પ્રિન્ટિંગ મશીન ચલાવે છે, કેટલાક કટિંગ અને પેસ્ટિંગનું કામ કરે છે અને કેટલાક ઓફિસમાં. જ્યારે શાહી કે બોર્ડ ' +
    'ઓછું થવા લાગે છે, ત્યારે અમે સમયસર માંગણી મોકલીએ છીએ. બપોરે અમે તૈયાર બોક્સ ડિસ્પેચ માટે પેક કરીએ છીએ અને ' +
    'સ્ટોક રજિસ્ટર ભરીએ છીએ. સાંજે ઘરે જતાં પહેલાં અમે મશીનો બંધ કરીએ છીએ, સ્ટોર રૂમ બંધ કરીએ છીએ અને ખાતરી ' +
    'કરીએ છીએ કે પ્લાન્ટ રાત માટે સુરક્ષિત છે.',
  Marathi:
    'नमस्कार. हे रेकॉर्डिंग यासाठी आहे की TalkIMS माझा आवाज ओळखू शकेल. आमच्या प्लांटमध्ये रोज सकाळी लवकर काम ' +
    'सुरू होते. पहिला ट्रक साधारणपणे आठ वाजण्याआधी येतो, ज्यात कागदाचे रीळ, बोर्डच्या शीट आणि शाईचे ड्रम असतात. ' +
    'आम्ही प्रत्येक डिलिव्हरी ऑर्डरशी जुळवून पाहतो, रीळांचे वजन करतो आणि जो माल ओला, फाटलेला किंवा कमी असेल तो ' +
    'लिहून ठेवतो. त्यानंतर संपूर्ण टीम दहा मिनिटांसाठी भेटते आणि दिवसाचे काम ठरवते. काही लोक प्रिंटिंग मशीन ' +
    'चालवतात, काही कटिंग आणि पेस्टिंगचे काम करतात आणि काही ऑफिसमध्ये. जेव्हा शाई किंवा बोर्ड कमी होऊ लागतो, ' +
    'तेव्हा आम्ही वेळेवर मागणी पाठवतो. दुपारी आम्ही तयार बॉक्स डिस्पॅचसाठी पॅक करतो आणि स्टॉक रजिस्टर भरतो. ' +
    'संध्याकाळी घरी जाण्याआधी आम्ही मशीन बंद करतो, स्टोअर रूमला कुलूप लावतो आणि प्लांट रात्रीसाठी सुरक्षित आहे ' +
    'याची खात्री करतो.',
  Tamil:
    'வணக்கம். TalkIMS என் குரலை அடையாளம் காண்பதற்காக இந்தப் பதிவு செய்யப்படுகிறது. எங்கள் தொழிற்சாலையில் ' +
    'ஒவ்வொரு நாளும் காலையில் சீக்கிரமாக வேலை தொடங்குகிறது. முதல் லாரி பொதுவாக எட்டு மணிக்கு முன்பே வந்துவிடும். ' +
    'அதில் காகித ரீல்கள், அட்டைத் தாள்கள் மற்றும் மை டிரம்கள் இருக்கும். ஒவ்வொரு டெலிவரியையும் ஆர்டருடன் ' +
    'ஒப்பிட்டுப் பார்க்கிறோம், ரீல்களை எடை போடுகிறோம், ஈரமான, கிழிந்த அல்லது குறைவான பொருட்களைக் ' +
    'குறித்துக்கொள்கிறோம். அதன் பிறகு குழு முழுவதும் பத்து நிமிடங்கள் கூடி அன்றைய வேலையைத் திட்டமிடுகிறது. சிலர் ' +
    'அச்சு இயந்திரத்தை இயக்குகிறார்கள், சிலர் வெட்டுதல் மற்றும் ஒட்டுதல் வேலை செய்கிறார்கள், சிலர் அலுவலகத்தில். ' +
    'மை அல்லது அட்டை குறையத் தொடங்கும்போது, நாங்கள் சரியான நேரத்தில் கோரிக்கை அனுப்புகிறோம். மதியம் தயாரான ' +
    'பெட்டிகளை அனுப்புவதற்காகப் பேக் செய்கிறோம். மாலையில் வீட்டுக்குச் செல்லும் முன், இயந்திரங்களை அணைத்து, ' +
    'ஸ்டோர் அறையைப் பூட்டி, இரவுக்குத் தொழிற்சாலை பாதுகாப்பாக இருக்கிறதா என்று பார்க்கிறோம்.',
  Telugu:
    'నమస్కారం. TalkIMS నా గొంతును గుర్తించడానికి ఈ రికార్డింగ్ చేస్తున్నాం. మా ప్లాంట్‌లో ప్రతి రోజు ఉదయం ' +
    'తొందరగా పని మొదలవుతుంది. మొదటి లారీ సాధారణంగా ఎనిమిది గంటలకు ముందే వస్తుంది. అందులో కాగితం రీళ్లు, ' +
    'బోర్డు షీట్లు, ఇంక్ డ్రమ్ములు ఉంటాయి. ప్రతి డెలివరీని ఆర్డర్‌తో సరిపోల్చి చూస్తాం, రీళ్ల బరువు చూస్తాం, ' +
    'తడిసిన, చిరిగిన లేదా తక్కువగా ఉన్న సామానును రాసుకుంటాం. ఆ తర్వాత టీమ్ మొత్తం పది నిమిషాలు కలిసి ఆ రోజు ' +
    'పనిని ప్లాన్ చేస్తుంది. కొందరు ప్రింటింగ్ మెషిన్ నడుపుతారు, కొందరు కటింగ్, పేస్టింగ్ పని చేస్తారు, కొందరు ' +
    'ఆఫీసులో. ఇంక్ లేదా బోర్డు తగ్గడం మొదలైనప్పుడు, సమయానికి అభ్యర్థన పంపిస్తాం. మధ్యాహ్నం తయారైన బాక్సులను ' +
    'డిస్పాచ్ కోసం ప్యాక్ చేస్తాం. సాయంత్రం ఇంటికి వెళ్ళే ముందు, మెషిన్లు ఆపి, స్టోర్ గదికి తాళం వేసి, రాత్రికి ' +
    'ప్లాంట్ సురక్షితంగా ఉందో లేదో చూస్తాం.',
  Bengali:
    'নমস্কার। TalkIMS যাতে আমার গলা চিনতে পারে, সেই জন্য এই রেকর্ডিং। আমাদের কারখানায় প্রতিদিন সকালে ' +
    'তাড়াতাড়ি কাজ শুরু হয়। প্রথম ট্রাক সাধারণত আটটার আগেই চলে আসে, তাতে থাকে কাগজের রিল, বোর্ডের শিট আর ' +
    'কালির ড্রাম। আমরা প্রতিটি ডেলিভারি অর্ডারের সঙ্গে মিলিয়ে দেখি, রিল ওজন করি, আর যে মাল ভেজা, ছেঁড়া বা কম, ' +
    'তা লিখে রাখি। তারপর পুরো দল দশ মিনিটের জন্য একসঙ্গে বসে দিনের কাজ ঠিক করে। কেউ প্রিন্টিং মেশিন চালায়, ' +
    'কেউ কাটিং আর পেস্টিংয়ের কাজ করে, আর কেউ অফিসে। কালি বা বোর্ড কমতে শুরু করলে আমরা সময়মতো চাহিদা ' +
    'পাঠাই। দুপুরে আমরা তৈরি বাক্সগুলো ডিসপ্যাচের জন্য প্যাক করি। সন্ধ্যায় বাড়ি যাওয়ার আগে আমরা মেশিন বন্ধ করি, ' +
    'স্টোর রুমে তালা দিই এবং দেখি রাতের জন্য কারখানা নিরাপদ কি না।',
  Other:
    'Speak freely for about a minute in your language: introduce yourself, describe your work and what a ' +
    'normal day looks like for you.',
}

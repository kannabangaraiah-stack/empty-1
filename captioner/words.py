"""Word lists for writing Hinglish. Add your own words here: "देवनागरी roman"."""


def _pairs(text):
    items = text.split()
    return dict(zip(items[::2], items[1::2]))


# English words the model sometimes writes in Hindi letters.
ENGLISH = _pairs("""
स्टॉक stock स्टॉक्स stocks मार्केट market मार्केट्स markets शेयर share शेयर्स shares
इन्वेस्ट invest इन्वेस्टमेंट investment इन्वेस्टर investor इन्वेस्टर्स investors
इन्वेस्टिंग investing फंड fund फंड्स funds म्यूचुअल mutual पोर्टफोलियो portfolio
रिस्क risk रिटर्न return रिटर्न्स returns प्रॉफिट profit लॉस loss बैंक bank बैंकिंग banking
फाइनेंस finance फाइनेंशियल financial लोन loan क्रेडिट credit डेबिट debit कार्ड card
इंटरेस्ट interest रेट rate टैक्स tax बजट budget सेविंग saving सेविंग्स savings
कंपनी company कंपनीज companies कम्पनी company बिजनेस business बिज़नेस business
स्टार्टअप startup फाउंडर founder कस्टमर customer कस्टमर्स customers क्लाइंट client
प्रोडक्ट product प्रोडक्ट्स products सर्विस service प्राइस price सेल sale सेल्स sales
मार्केटिंग marketing ब्रांड brand डील deal प्लान plan प्लानिंग planning टारगेट target
ऑफिस office जॉब job जॉब्स jobs इंटरव्यू interview रिज्यूमे resume सैलरी salary
मैनेजर manager टीम team मीटिंग meeting प्रोजेक्ट project रिपोर्ट report डेटा data डाटा data
कॉलेज college स्कूल school एग्जाम exam कोर्स course क्लास class स्टूडेंट student
स्टूडेंट्स students टीचर teacher डिग्री degree स्किल skill स्किल्स skills
वीडियो video वीडियोज videos ऑडियो audio चैनल channel सब्सक्राइब subscribe लाइक like
कमेंट comment फॉलो follow रील reel रील्स reels कंटेंट content क्रिएटर creator एडिट edit
एडिटिंग editing एडिटर editor कैमरा camera फोटो photo म्यूजिक music इफेक्ट effect
यूट्यूब YouTube इंस्टाग्राम Instagram फेसबुक Facebook व्हाट्सएप WhatsApp गूगल Google
ट्विटर Twitter लिंक्डइन LinkedIn चैटजीपीटी ChatGPT
कंप्यूटर computer कम्प्यूटर computer लैपटॉप laptop मोबाइल mobile फोन phone फ़ोन phone
इंटरनेट internet ऑनलाइन online ऑफलाइन offline वेबसाइट website ऐप app एप app ऐप्स apps
सॉफ्टवेयर software हार्डवेयर hardware कोड code कोडिंग coding फाइल file फ़ाइल file
फोल्डर folder लिंक link बटन button क्लिक click डाउनलोड download अपलोड upload
सर्वर server क्लाउड cloud डेटाबेस database नेटवर्क network सिस्टम system टूल tool टूल्स tools
टेक्नोलॉजी technology डिजिटल digital मशीन machine लर्निंग learning मॉडल model एआई AI
प्रॉब्लम problem सॉल्यूशन solution आइडिया idea टॉपिक topic पॉइंट point क्वेश्चन question
आंसर answer एग्जांपल example बेसिक basic सिंपल simple इंपॉर्टेंट important
इम्पॉर्टेन्ट important स्टेप step स्टेप्स steps लेवल level टाइप type ग्रुप group
टाइम time मिनट minute सेकंड second डेली daily वीक week मंथ month ईयर year
नंबर number परसेंट percent पर्सेंट percent स्टार्ट start स्टॉप stop चेक check
ट्राई try यूज use यूज़ use शेड्यूल schedule अपडेट update न्यूज news न्यूज़ news
गाइज guys फ्रेंड्स friends हेलो hello हैलो hello ओके okay थैंक्यू thank-you सॉरी sorry
प्लीज please लाइफ life हेल्थ health डॉक्टर doctor हॉस्पिटल hospital पुलिस police
ट्रेन train बस bus टिकट ticket होटल hotel रेस्टोरेंट restaurant पार्टी party गेम game
गेम्स games फिल्म film मूवी movie टीवी TV शॉपिंग shopping ऑर्डर order पेमेंट payment
""")
del ENGLISH["बस"]  # nearly always the Hindi word ("enough/just")

# Everyday spellings that sound-by-sound rules would get wrong.
HINDI = _pairs("""
मैं main में mein हम hum तुम tum आप aap वह woh वो woh यह yeh ये ye वे ve मेरा mera मेरे mere
मेरी meri हमारा hamara हमारे hamare हमारी hamari तुम्हारा tumhara आपका aapka आपके aapke
आपकी aapki उसका uska उसके uske उसकी uski इसका iska इसके iske इसकी iski मुझे mujhe हमें humein
उन्हें unhe इन्हें inhe उसे use इसे ise आपको aapko हमको humko मुझको mujhko उनका unka उनके unke
उनकी unki इनका inka इनके inke किसका kiska किसी kisi कोई koi कुछ kuch सब sab सभी sabhi
अपना apna अपने apne अपनी apni खुद khud
है hai हैं hain हूं hoon हूँ hoon हो ho था tha थे the थी thi थीं thi होगा hoga होगी hogi होंगे honge
होता hota होती hoti होते hote हुआ hua हुई hui हुए hue रहा raha रहे rahe रही rahi गया gaya गई gayi
गयी gayi गए gaye गये gaye किया kiya की ki के ke का ka को ko से se ने ne पर par तक tak
करना karna करने karne करनी karni करते karte करता karta करती karti करो karo करें karein कर kar
करेंगे karenge करूंगा karunga करूँगा karunga करेगा karega दिया diya दी di दिए diye लिया liya
लिए liye लिये liye देना dena देते dete लेना lena लेते lete जाना jaana जाता jaata जाती jaati
जाते jaate जाएगा jayega जाएगी jayegi जाएंगे jayenge आना aana आता aata आती aati आते aate
आया aaya आए aaye आई aayi आएगा aayega चाहिए chahiye चाहते chahte चाहता chahta सकता sakta
सकते sakte सकती sakti पाता paata बोला bola कहा kaha कहते kehte कहना kehna रहना rehna
रहता rehta रहते rehte पहला pehla पहले pehle पहली pehli दूसरा doosra दूसरे doosre दूसरी doosri
देखो dekho देखें dekhein देखना dekhna देखते dekhte समझना samajhna समझ samajh बताना batana
बताऊंगा bataunga बताऊँगा bataunga बनाना banana बनाते banate बना bana मिलना milna मिलता milta
क्या kya क्यों kyon क्योंकि kyonki कैसे kaise कैसा kaisa कैसी kaisi कब kab कहां kahan कहाँ kahan
कौन kaun कौनसा kaunsa कितना kitna कितने kitne कितनी kitni जो jo जब jab तब tab अब ab अभी abhi
कभी kabhi तो to भी bhi ही hi ना na न na नहीं nahi नही nahi मत mat और aur या ya लेकिन lekin
मगर magar अगर agar फिर phir इसलिए isliye बल्कि balki यानी yaani जैसे jaise जैसा jaisa ऐसा aisa
ऐसे aise ऐसी aisi वैसे waise यहां yahan यहाँ yahan वहां wahan वहाँ wahan वहीं wahin यहीं yahin
आज aaj कल kal बहुत bahut थोड़ा thoda थोड़ी thodi ज्यादा zyada ज़्यादा zyada कम kam सिर्फ sirf
बस bas बारे baare साथ saath बाद baad पास paas अंदर andar बाहर bahar ऊपर upar नीचे neeche आगे aage
पीछे peeche सामने saamne तरह tarah तरफ taraf वाला wala वाले wale वाली wali
अच्छा achha अच्छे achhe अच्छी achhi सही sahi गलत galat बड़ा bada बड़े bade बड़ी badi छोटा chhota
छोटे chhote छोटी chhoti नया naya नई nayi नए naye पूरा poora पूरी poori पूरे poore बिल्कुल bilkul
पैसा paisa पैसे paise काम kaam लोग log लोगों logon बात baat बातें baatein चीज cheez चीज़ cheez
चीजें cheezein दिन din साल saal समय samay वक्त waqt घर ghar दोस्त dost दोस्तों doston दोस्तो dosto
नमस्ते namaste नमस्कार namaskar धन्यवाद dhanyavaad शुक्रिया shukriya भाई bhai यार yaar जी ji
हां haan हाँ haan एक ek दो do तीन teen चार chaar पांच paanch पाँच paanch छह chhah सात saat आठ aath
नौ nau दस das सौ sau हजार hazaar हज़ार hazaar लाख lakh करोड़ crore रुपये rupaye रुपए rupaye
जरूर zaroor ज़रूर zaroor जरूरी zaroori ज़रूरी zaroori शुरू shuru दुनिया duniya देश desh
भारत Bharat हिंदी Hindi हिन्दी Hindi मुंबई Mumbai दिल्ली Delhi बेंगलुरु Bengaluru
आपने aapne सवाल sawal जवाब jawab आसान aasaan जानवर jaanwar स्वास्थ्य swasthya समस्या samasya
महत्वपूर्ण mahatvapurn कीजिए kijiye बोलिए boliye सत्य satya मित्र mitra राज्य rajya
हैदराबाद Hyderabad चेन्नई Chennai कोलकाता Kolkata पुणे Pune
""")

import { Head, SOURCE_STYLE } from '../ui.jsx'

const DOCS = {
  overture: {
    gives: 'الاسم (والاسم العربي والإنجليزي)، تصنيف النشاط، درجة الثقة، الهواتف، البريد، المواقع، الحسابات الاجتماعية، العنوان، المدينة، المنطقة، الإحداثيات. المصدر الفرعي (meta، Microsoft، Foursquare، BrightQuery، AllThePlaces، Uberall، PinMeTo…) يصبح «Overture Maps - <المصدر>».',
    licence: 'CDLA Permissive 2.0 أو ODbL حسب المصدر الفرعي.',
  },
  osm: {
    gives: 'الاسم (name:ar وname:en)، وسم OSM كتصنيف فرعي، الهاتف والجوال، البريد، الموقع، الروابط الاجتماعية، العنوان، المدينة، المنطقة، الإحداثيات.',
    licence: 'ODbL 1.0 — مع الإشارة إلى «© OpenStreetMap contributors».',
  },
  wikidata: {
    gives: 'الاسم بالإنجليزية والعربية، النوع، الموقع الرسمي، الهاتف، البريد، رمز LEI، مدينة المقر، الإحداثيات.',
    licence: 'CC0.',
  },
  gleif: {
    gives: 'الاسم القانوني، الأسماء الأخرى، عنوان المقر، المدينة، المنطقة، رمز LEI. لا يعطي هواتف أو بريدًا، فلا يمر وحده إلا بشرط «بدون شرط»؛ غالبًا يؤكد الأنشطة الموجودة في المصادر الأخرى ويضيف عناوينها (Wikidata + GLEIF، OpenStreetMap + GLEIF).',
    licence: 'CC0.',
  },
  fsq: {
    gives: 'الاسم، تصنيف Foursquare، الهاتف، الموقع، البريد، فيسبوك، إنستغرام، العنوان، المدينة، المنطقة، الإحداثيات.',
    licence: 'Apache 2.0 — يحتاج رمز Hugging Face مجاني وقبول الشروط.',
  },
  atp: {
    gives: 'فروع العلامات التجارية (بنوك، صيدليات، مطاعم، متاجر، سيارات…) مع الهاتف والبريد والموقع والعنوان والإحداثيات.',
    licence: 'CC0.',
  },
  google: {
    gives: 'الاسم، النوع، الهاتف الدولي، الموقع، العنوان الكامل، المدينة، المنطقة، الإحداثيات، حالة النشاط.',
    licence: 'مدفوع ويخضع لشروط Google Maps Platform (قيود على التخزين).',
  },
  gmaps: {
    gives: 'عبر Apify: كل نتائج خرائط Google لعبارات كل قطاع × أكبر مدن الدولة (بلا حد الـ60 نتيجة): الاسم، التصنيف، الهاتف، الموقع، العنوان، المدينة، المنطقة، الإحداثيات؛ ومع «بيانات التواصل» البريد وفيسبوك وإنستغرام ولينكدإن من موقع النشاط. نتائج كل مدينة تُحفظ فلا تُدفع مرتين عند الاستئناف.',
    licence: 'بيانات عامة من خرائط Google عبر خدمة Apify المدفوعة. راجع شروط Google وقوانين حماية البيانات قبل الاستخدام التسويقي.',
  },
  here: {
    gives: 'أكثف 200 منطقة في الدولة، وتُقسَّم كل دائرة ممتلئة (100 نتيجة) إلى أربع: الاسم، تصنيف HERE، الهاتف، الجوال، البريد، الموقع، العنوان، المدينة، المنطقة، الإحداثيات.',
    licence: 'يخضع لشروط HERE (قيود على التخزين وإعادة التوزيع).',
  },
  tomtom: {
    gives: 'نفس طريقة HERE: الاسم، التصنيف، الهاتف، الموقع، العنوان، المدينة، المنطقة، الإحداثيات.',
    licence: 'يخضع لشروط TomTom (قيود على التخزين وإعادة التوزيع).',
  },
  companies_house: {
    gives: 'الاسم القانوني، رقم الشركة، العنوان المسجل، المدينة، المقاطعة، الرمز البريدي، نشاط SIC (يُربط بالقطاعات).',
    licence: 'Open Government Licence.',
  },
  web: {
    gives: 'البريد (روابط mailto والنص، مع تفضيل بريد نطاق الموقع)، الهاتف (روابط tel والأرقام الصالحة للدولة)، فيسبوك، إنستغرام، لينكدإن. تظهر في «حقول مُكمّلة».',
    licence: 'بيانات منشورة علنًا على مواقع الشركات نفسها.',
  },
  facebook: {
    gives: 'بعد قراءة المواقع، لكل عميل له صفحة فيسبوك وينقصه بريد أو هاتف: البريد، الهاتف، الموقع، العنوان من الصفحة (عبر Apify، كل صفحة مرة واحدة). لا يجد أنشطة جديدة: فيسبوك لا يتيح البحث عن الصفحات، فيُكمّل العملاء الموجودين.',
    licence: 'صفحات أعمال عامة عبر خدمة Apify المدفوعة. راجع شروط Meta وقوانين حماية البيانات قبل الاستخدام التسويقي.',
  },
}

export default function Sources() {
  return (
    <>
      <Head label="مرجع" title="من أين تأتي البيانات، وكيف تُجمع" />
      <div className="sources rise" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 18 }}>
        {Object.entries(SOURCE_STYLE).map(([k, s]) => (
          <div key={k} className="card" style={{ display: 'grid', gap: 12, alignContent: 'start' }}>
            <div className="source__top">
              <div className="source__logo" style={{ background: s.color }}>{s.short}</div>
              <div className="source__name" style={{ fontSize: 16, alignSelf: 'center' }}>{s.name}</div>
            </div>
            <p className="source__desc"><b style={{ color: 'var(--ink)', fontWeight: 500 }}>البيانات: </b>{DOCS[k].gives}</p>
            <p className="source__desc"><b style={{ color: 'var(--ink)', fontWeight: 500 }}>الترخيص: </b>{DOCS[k].licence}</p>
          </div>
        ))}
      </div>
    </>
  )
}

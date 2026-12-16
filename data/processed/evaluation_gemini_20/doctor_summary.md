# Clinical Translation Review Summary

- **Evaluated at (UTC):** 2026-12-14T22:04:14.111113+00:00
- **Translation model:** amazon-translate
- **Embedding model:** amazon.titan-embed-text-v2:0
- **Source:** `data/processed/gemini_20_translated.tsv`

## Batch Overview

| Metric | Value |
|---|---|
| Total instructions evaluated | 20 |
| PASS (Ready for patient) | 7 (35.0%) |
| REVIEW (Clinician glance) | 2 (10.0%) |
| HOLD (Human review required) | 11 (55.0%) |
| Layer 1 clinical safety flags | 11 |
| Avg meaning match (primary) | 87.0% |
| Min meaning match (worst case) | 75.1% |
| Avg back-translation similarity | 87.0% |
| Avg reference similarity (ES) | N/A |
| Avg chrF (lexical baseline) | N/A |
| Avg / Max translation latency | 234.42 ms / 426.68 ms |

## Instruction-by-Instruction Review (Highest Risk First)

### [HOLD] `13`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Methylprednisolone' missing or altered.

- **Original (EN):** Methylprednisolone 40 mg + 1 mL 1% lidocaine injected into the left first dorsal extensor compartment. Wear the custom thermoplastic thumb spica splint during tandem cradle holds for 14 days, removing it only for warm Epsom-salt soaks after the evening feed.
- **Patient Translation (ES):** 40 mg de metilprednisolona + 1 ml de lidocaína al 1% inyectados en el primer compartimento extensor dorsal izquierdo. Utilice la férula termoplástica con forma de espina para el pulgar hecha a medida durante 14 días en la cuna en tándem, y quítela únicamente para remojarla en agua tibia con sal de Epsom después de amamantar por la noche.
- **Back-Translation (ES -> EN):** 40 mg of methylprednisolone + 1 ml of 1% lidocaine injected into the first left dorsal extensor compartment. Use the custom-made thermoplastic spine-shaped thumb splint for 14 days in the tandem crib, and remove it only to be soaked in warm water with Epsom salt after breastfeeding at night.
- **Checks & Scores:** Numbers/doses: OK (40, 1, 14) | Negations: OK (none) | Drug names: MISSING (Methylprednisolone) | Length: OK (1.31x) | Meaning match: 77.7%
- **Detailed Layer 2:** back-trans=77.7%, ref-ES=N/A, cross-EN/ES=36.9%, chrF=N/A

### [HOLD] `02`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Instill' missing or altered.

- **Original (EN):** Instill 2 gtts ciprofloxacin/dexamethasone otic AU BID x 5d. Do not equalize via Valsalva until cleared at your hyperbaric physical; when lying on your left side for the drops, keep the cabin hatch ajar and use the blue timer rather than counting breaths.
- **Patient Translation (ES):** Instile 2 gtts de ciprofloxacino/dexametasona ótica AU BID x 5 días. No iguales con Valsalva hasta que te den el visto bueno de tu examen físico hiperbárico; cuando te acuestes sobre tu lado izquierdo para recibir las gotas, mantén la escotilla de la cabina entreabierta y utiliza el cronómetro azul en lugar de contar las respiraciones.
- **Back-Translation (ES -> EN):** Instill 2 drops of ciprofloxacin/dexamethasone optic AU BID for 5 days. Not the same with Valsalva until you get the go-ahead for your hyperbaric physical exam; when you lie down on your left side to receive the drops, keep the cabin hatch ajar and use the blue stopwatch instead of counting your breaths.
- **Checks & Scores:** Numbers/doses: OK (2, 5) | Negations: OK (preserved) | Drug names: MISSING (Instill) | Length: OK (1.32x) | Meaning match: 77.7%
- **Detailed Layer 2:** back-trans=77.7%, ref-ES=N/A, cross-EN/ES=74.5%, chrF=N/A

### [HOLD] `15`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: number/dose '10' missing or altered; medication/brand name 'BID' missing or altered.

- **Original (EN):** Doxycycline hyclate 100 mg PO BID x 10d; remain upright for at least 30 minutes after swallowing with a full glass of water, and separate from your calcium-fortified oat milk by 2 hours. Switch to polycarbonate eyeglasses while handling the gyrfalcon in dusty mews.
- **Patient Translation (ES):** Hiclato de doxiciclina 100 mg por vía oral dos veces al día; manténgase erguido durante al menos 30 minutos después de tragar con un vaso lleno de agua y sepárese de la leche de avena fortificada con calcio cada 2 horas. Cambie a anteojos de policarbonato mientras manipula el gerifalte mientras maulles polvoriento.
- **Back-Translation (ES -> EN):** Doxycycline hyclate 100 mg orally twice daily; stand upright for at least 30 minutes after swallowing with a full glass of water and separate from calcium-fortified oat milk every 2 hours. Switch to polycarbonate eyeglasses while handling the gerifalte while meowing dusty.
- **Checks & Scores:** Numbers/doses: MISSING (10) | Negations: OK (none) | Drug names: MISSING (BID) | Length: OK (1.19x) | Meaning match: 77.7%
- **Detailed Layer 2:** back-trans=77.7%, ref-ES=N/A, cross-EN/ES=54.9%, chrF=N/A

### [HOLD] `12`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'BID' missing or altered; medication/brand name 'Pantoprazole' missing or altered.

- **Original (EN):** Pantoprazole 40 mg PO 30 minutes before your pre-shift meal, and budesonide/formoterol 160/4.5 mcg, 2 inhalations BID. Wipe coal dust from the mouthpiece with a dry microfiber cloth—never compressed air—and rinse and spit before descending the shaft.
- **Patient Translation (ES):** Pantoprazol 40 mg por vía oral 30 minutos antes de la comida antes del turno y budesónida/formoterol 160/4,5 mcg, 2 inhalaciones dos veces al día. Limpia el polvo de carbón de la boquilla con un paño de microfibra seco (nunca con aire comprimido) y enjuaga y escupe antes de descender por el tubo.
- **Back-Translation (ES -> EN):** Pantoprazole 40 mg orally 30 minutes before a meal before the shift and budesonide/formoterol 160/4.5 mcg, 2 inhalations twice a day. Clean the carbon dust from the nozzle with a dry microfiber cloth (never with compressed air) and rinse and spit before descending through the tube.
- **Checks & Scores:** Numbers/doses: OK (40, 30, 160, 4.5, 2) | Negations: OK (preserved) | Drug names: MISSING (BID, Pantoprazole) | Length: OK (1.19x) | Meaning match: 83.1%
- **Detailed Layer 2:** back-trans=83.1%, ref-ES=N/A, cross-EN/ES=64.7%, chrF=N/A

### [HOLD] `14`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Colchicine' missing or altered.

- **Original (EN):** Colchicine 1.2 mg PO at first twinge, followed by 0.6 mg 1 hour later (max 1.8 mg/24h). During tasting flights, spit every sample rather than swallowing, hydrate with 250 mL still mineral water per 3 pours, and wear the wide-toe-box leather derby shoes.
- **Patient Translation (ES):** 1,2 mg de colchicina por vía oral en la primera punzada, seguidos de 0,6 mg 1 hora después (máximo 1,8 mg/24 h). Durante los vuelos de degustación, escupe todas las muestras en lugar de tragarlas, hidrátate con 250 ml de agua mineral sin gas cada 3 tragos y ponte unos zapatos derby de piel de punta ancha.
- **Back-Translation (ES -> EN):** 1.2 mg of colchicine taken orally at the first bite, followed by 0.6 mg 1 hour later (maximum 1.8 mg/24 h). During tasting flights, spit out all the samples instead of swallowing them, hydrate with 250 ml of still mineral water every 3 drinks and put on wide-toed leather derby shoes.
- **Checks & Scores:** Numbers/doses: OK (1.2, 0.6, 1, 1.8, 24, 250, 3) | Negations: OK (none) | Drug names: MISSING (Colchicine) | Length: OK (1.21x) | Meaning match: 85.3%
- **Detailed Layer 2:** back-trans=85.3%, ref-ES=N/A, cross-EN/ES=70.1%, chrF=N/A

### [HOLD] `19`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Voriconazole' missing or altered.

- **Original (EN):** Voriconazole 200 mg PO q12h on an empty stomach (1 hour before or after meals). Apply broad-spectrum zinc oxide SPF 50+ to all exposed skin even during overcast field forays under forest canopy, and wear UV-400 wraparound shields over your loupe.
- **Patient Translation (ES):** Voriconazol 200 mg por vía oral cada 12 h con el estómago vacío (1 hora antes o después de las comidas). Aplique óxido de zinc de amplio espectro SPF 50+ en toda la piel expuesta, incluso durante las incursiones de campo nubladas bajo la copa del bosque, y use protectores envolventes contra los rayos UV-400 sobre la lupa.
- **Back-Translation (ES -> EN):** Voriconazole 200 mg orally every 12 h on an empty stomach (1 hour before or after meals). Apply broad-spectrum zinc oxide SPF 50+ to all exposed skin, even during cloudy field trips under the forest canopy, and use wrap-around UV-400 protectors over the magnifying glass.
- **Checks & Scores:** Numbers/doses: OK (200, 1, 50, 400) | Negations: OK (none) | Drug names: MISSING (Voriconazole) | Length: OK (1.31x) | Meaning match: 85.6%
- **Detailed Layer 2:** back-trans=85.6%, ref-ES=N/A, cross-EN/ES=75.4%, chrF=N/A

### [HOLD] `03`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: number/dose '4' missing or altered.

- **Original (EN):** Botulinum toxin A, 2.5 units IM into the left flexor digitorum superficialis (4th fascicle) under EMG guidance. Abstain from Paganini caprices and double-stops for 72 hours; practice open-string bowing only while seated in the armless wooden chair.
- **Patient Translation (ES):** Toxina botulínica A, 2,5 unidades IM en el flexor digitorum superficialis izquierdo (cuarto fascículo) bajo la guía de una EMG. Absténgase de los caprichos y las paradas dobles de Paganini durante 72 horas; practique inclinarse con cuerdas abiertas solo mientras esté sentado en la silla de madera sin brazos.
- **Back-Translation (ES -> EN):** Botulinum toxin A, 2.5 IM units in the left flexor digitorum superficialis (fourth fascicle) under the guidance of an EMG. Refrain from Paganini's whims and double stops for 72 hours; practice bowing with open ropes only while seated in the armless wooden chair.
- **Checks & Scores:** Numbers/doses: MISSING (4) | Negations: OK (none) | Drug names: OK (EMG, Paganini) | Length: OK (1.25x) | Meaning match: 86.8%
- **Detailed Layer 2:** back-trans=86.8%, ref-ES=N/A, cross-EN/ES=60.7%, chrF=N/A

### [HOLD] `06`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'TID' missing or altered.

- **Original (EN):** Gabapentin 300 mg PO TID; take the midday dose 45 minutes prior to your pureed lunch rather than with it, and do not apply the lidocaine 5% patch to the distal residual limb within 4 hours of donning your silicone liners.
- **Patient Translation (ES):** Gabapentina 300 mg por vía oral; tome la dosis del mediodía 45 minutos antes de la comida hecha puré en lugar de acompañarla, y no aplique el parche de lidocaína al 5% en la extremidad residual distal dentro de las 4 horas posteriores a la colocación de los forros de silicona.
- **Back-Translation (ES -> EN):** Gabapentin 300 mg orally; take the midday dose 45 minutes before the pureed meal instead of accompanying it, and do not apply the 5% lidocaine patch to the distal residual limb within 4 hours after placing the silicone liners.
- **Checks & Scores:** Numbers/doses: OK (300, 45, 5, 4) | Negations: OK (preserved) | Drug names: MISSING (TID) | Length: OK (1.25x) | Meaning match: 89.9%
- **Detailed Layer 2:** back-trans=89.9%, ref-ES=N/A, cross-EN/ES=74.0%, chrF=N/A

### [HOLD] `17`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Duloxetine' missing or altered.

- **Original (EN):** Duloxetine 60 mg PO qAM. Apply capsaicin 0.075% cream sparingly to the plantar surfaces using nitrile gloves—never bare hands—before putting on cotton socks, and ensure the fume extractor hood is running at 100 CFM before uncapping dammar varnish.
- **Patient Translation (ES):** Duloxetina 60 mg por vía oral Aplique la crema de capsaicina al 0,075% con moderación en las superficies plantares con guantes de nitrilo (nunca con las manos descubiertas) antes de ponerse los calcetines de algodón, y asegúrese de que la campana extractora de humos funciona a 100 CFM antes de destapar el barniz Dammar.
- **Back-Translation (ES -> EN):** Duloxetine 60 mg orally Apply 0.075% capsaicin cream sparingly to the plantar surfaces with nitrile gloves (never with bare hands) before putting on cotton socks, and make sure the fume hood works at 100 CFM before uncovering the Dammar varnish.
- **Checks & Scores:** Numbers/doses: OK (60, 0.075, 100) | Negations: OK (preserved) | Drug names: MISSING (Duloxetine) | Length: OK (1.30x) | Meaning match: 93.0%
- **Detailed Layer 2:** back-trans=93.0%, ref-ES=N/A, cross-EN/ES=61.1%, chrF=N/A

### [HOLD] `05`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: number/dose '10000' missing or altered.

- **Original (EN):** Melatonin 0.5 mg SL exactly 5 hours before your scheduled blackout-curtain sleep window (typically 04:30), followed by 30 minutes of 10,000-lux blue-enriched light at 13:00 while eating your high-protein meal; avoid sunglasses on your commute home unless glare exceeds comfort.
- **Patient Translation (ES):** 0,5 mg SL de melatonina exactamente 5 horas antes de la hora programada para dormir con cortinas opacas (normalmente a las 04:30), seguida de 30 minutos de luz azul enriquecida con 10 000 lux a las 13:00 mientras comes una comida rica en proteínas; evita las gafas de sol cuando viajes a casa, a menos que el deslumbramiento supere la comodidad.
- **Back-Translation (ES -> EN):** 0.5 mg SL of melatonin exactly 5 hours before the scheduled time to sleep with blackout curtains (normally at 04:30), followed by 30 minutes of blue light enriched with 10,000 lux at 13:00 while eating a protein-rich meal; avoid sunglasses when traveling home, unless glare outweighs comfort.
- **Checks & Scores:** Numbers/doses: MISSING (10000) | Negations: OK (none) | Drug names: OK (Melatonin) | Length: OK (1.25x) | Meaning match: 94.5%
- **Detailed Layer 2:** back-trans=94.5%, ref-ES=N/A, cross-EN/ES=58.3%, chrF=N/A

### [HOLD] `04`

**Verdict:** HOLD - Human translator review required — Clinical safety check flagged: medication/brand name 'Carry' missing or altered.

- **Original (EN):** Carry 2 epinephrine 0.3 mg auto-injectors in the insulated canvas pouch strapped to your left thigh, never inside your ventilated bee suit. Practice deploying the trainer device using only your index and middle fingers against the outer thigh seam.
- **Patient Translation (ES):** Lleve 2 autoinyectores de 0,3 mg de epinefrina en la bolsa de lona aislante atada al muslo izquierdo, nunca dentro de su traje de abeja ventilado. Practica el uso del dispositivo de entrenamiento utilizando únicamente los dedos índice y medio contra la costura exterior del muslo.
- **Back-Translation (ES -> EN):** Carry 2 autoinjectors of 0.3 mg of epinephrine in the insulating canvas bag tied to your left thigh, never inside your ventilated bee suit. Practice using the training device using only your index and middle fingers against the outer seam of the thigh.
- **Checks & Scores:** Numbers/doses: OK (2, 0.3) | Negations: OK (preserved) | Drug names: MISSING (Carry) | Length: OK (1.13x) | Meaning match: 96.0%
- **Detailed Layer 2:** back-trans=96.0%, ref-ES=N/A, cross-EN/ES=59.4%, chrF=N/A

### [REVIEW] `18`

**Verdict:** REVIEW - Clinician glance recommended — Clinical safety checks passed, but phrasing/meaning match is moderate (75.1%).

- **Original (EN):** Ipratropium bromide 0.03% nasal spray, 2 sprays per nostril 30 minutes before brass quintet rehearsals, paired with biphasic pursed-lip rescue breathing between fortissimo passages. Avoid menthol lozenges, which trigger paradoxical vocal fold adduction during circular breathing.
- **Patient Translation (ES):** Aerosol nasal con bromuro de ipratropio al 0,03%, 2 pulverizaciones por orificio nasal 30 minutos antes de los ensayos del quinteto de metal, combinado con respiración bifásica de rescate con labios fruncidos entre los pasajes del fortísimo. Evite las pastillas de mentol, que provocan una paradójica aducción de las cuerdas vocales durante la respiración circular.
- **Back-Translation (ES -> EN):** Nasal spray with 0.03% ipratropium bromide, 2 sprays per nostril 30 minutes before the metal quintet tests, combined with biphasic rescue breathing with pursed lips between the passages of the fort. Avoid menthol pills, which cause a paradoxical adduction of the vocal cords during circular breathing.
- **Checks & Scores:** Numbers/doses: OK (0.03, 2, 30) | Negations: OK (none) | Drug names: OK (none) | Length: OK (1.31x) | Meaning match: 75.1%
- **Detailed Layer 2:** back-trans=75.1%, ref-ES=N/A, cross-EN/ES=64.8%, chrF=N/A

### [REVIEW] `09`

**Verdict:** REVIEW - Clinician glance recommended — Clinical safety checks passed, but phrasing/meaning match is moderate (84.4%).

- **Original (EN):** Celecoxib 200 mg PO qAM with food, plus 1,000 mg sodium chloride tablets taken with 500 mL water 60 minutes before rigging checks. Avoid inverted spinal hangs on the silk apparatus until sternal tenderness drops below 2/10 on deep inspiration.
- **Patient Translation (ES):** Celecoxib 200 mg por vía oral con alimentos, más comprimidos de 1000 mg de cloruro de sodio tomados con 500 ml de agua 60 minutos antes de los controles fraudulentos. Evite que la columna vertebral invertida cuelgue del aparato de seda hasta que la sensibilidad del esternón descienda por debajo de 2/10 en caso de inspiración profunda.
- **Back-Translation (ES -> EN):** Celecoxib 200 mg taken orally with food, plus 1000 mg sodium chloride tablets taken with 500 ml of water 60 minutes before fraudulent checks. Prevent the inverted spine from hanging from the silk apparatus until the sensitivity of the sternum drops below 2/10 in case of deep inspiration.
- **Checks & Scores:** Numbers/doses: OK (200, 1000, 500, 60, 2, 10) | Negations: OK (none) | Drug names: OK (Celecoxib) | Length: OK (1.38x) | Meaning match: 84.4%
- **Detailed Layer 2:** back-trans=84.4%, ref-ES=N/A, cross-EN/ES=69.0%, chrF=N/A

### [PASS] `10`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (86.4%).

- **Original (EN):** Fluticasone propionate 50 mcg, 2 sprays per nostril qAM aiming toward the lateral canthus, followed by olfactory retraining sniffing rose, eucalyptus, clove, and lemon essential oil blotters for 20 seconds each at 08:00 and 20:00 before entering the compounding lab.
- **Patient Translation (ES):** 50 mcg de propionato de fluticasona, 2 pulverizaciones por fosa nasal, apuntando hacia el canto lateral, seguido de un reentrenamiento olfativo para oler papel secante de aceites esenciales de rosa, eucalipto, clavo y limón durante 20 segundos cada uno a las 08:00 y 20:00 antes de entrar en el laboratorio de composición.
- **Back-Translation (ES -> EN):** 50 mcg of fluticasone propionate, 2 sprays per nostril, pointing towards the lateral edge, followed by olfactory retraining to smell drying paper of rose, eucalyptus, clove and lemon essential oils for 20 seconds each at 08:00 and 20:00 before entering the composition laboratory.
- **Checks & Scores:** Numbers/doses: OK (50, 2, 20, 8, 0) | Negations: OK (none) | Drug names: OK (none) | Length: OK (1.21x) | Meaning match: 86.4%
- **Detailed Layer 2:** back-trans=86.4%, ref-ES=N/A, cross-EN/ES=64.4%, chrF=N/A

### [PASS] `08`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (87.0%).

- **Original (EN):** Potassium chloride 20 mEq ER tab PO BID with 16 oz of lukewarm electrolyte solution between glory-hole gathers. Do not crush or dissolve the wax-matrix tablet in your insulated flask, and wear the didymium clip-ons over your progressive lenses continuously.
- **Patient Translation (ES):** Cloruro de potasio de 20 mEq ER tab PO BID con 16 onzas de solución electrolítica tibia entre las acumulaciones de Glory Hole. No triture ni disuelva la pastilla matricial de cera en la petaca isotérmica, y coloque las pinzas de didimio sobre las lentes progresivas de forma continua.
- **Back-Translation (ES -> EN):** 20 mEq ER tab PO BID potassium chloride with 16 ounces of warm electrolyte solution between Glory Hole accumulations. Do not crush or dissolve the matrix wax tablet in the isothermal flask, and place the didymium tweezers on the progressive lenses continuously.
- **Checks & Scores:** Numbers/doses: OK (20, 16) | Negations: OK (preserved) | Drug names: OK (BID) | Length: OK (1.10x) | Meaning match: 87.0%
- **Detailed Layer 2:** back-trans=87.0%, ref-ES=N/A, cross-EN/ES=60.8%, chrF=N/A

### [PASS] `16`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (88.8%).

- **Original (EN):** Carbidopa/levodopa 25/100 mg PO at 07:00, 11:30, 16:00, and 20:30, crushed and mixed into 1 tablespoon of applesauce—never yogurt or protein shakes. Time your fine-soldering work on the HO-scale layout for 45 minutes post-dose when "on" state peaks.
- **Patient Translation (ES):** 25/100 mg de carbidopa/levodopa por vía oral a las 07:00, 11:30, 16:00 y 20:30, triturados y mezclados en 1 cucharada de puré de manzana, nunca en yogur ni batidos de proteínas. Realiza tus tareas de soldadura fina en el formato de escala HO durante 45 minutos después de la administración de la dosis, cuando el estado de «encendido» alcance su punto máximo.
- **Back-Translation (ES -> EN):** 25/100 mg of carbidopa/levodopa orally at 07:00, 11:30, 16:00 and 20:30, crushed and mixed in 1 tablespoon of apple puree, never in yogurt or protein shakes. Perform your fine welding tasks in the HO scale format for 45 minutes after dose administration, when the “on” state reaches its peak.
- **Checks & Scores:** Numbers/doses: OK (25, 100, 7, 0, 11, 30, 16, 20, 1, 45) | Negations: OK (preserved) | Drug names: OK (none) | Length: OK (1.44x) | Meaning match: 88.8%
- **Detailed Layer 2:** back-trans=88.8%, ref-ES=N/A, cross-EN/ES=72.5%, chrF=N/A

### [PASS] `01`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (90.3%).

- **Original (EN):** Take 1 tab (0.5 mg) clonazepam PO qHS. Use the magnifier lamp with the brass base—not the silver one—to verify the scored line before splitting, and keep the amber bottle in the left-hand drawer of your workbench away from the ultrasonic cleaner's humidity.
- **Patient Translation (ES):** Tome 1 comprimido (0,5 mg) de clonazepam PO QhS. Usa la lupa con base de latón (no la plateada) para comprobar la línea marcada antes de partir y mantén la botella de color ámbar en el cajón izquierdo de la mesa de trabajo, lejos de la humedad del limpiador ultrasónico.
- **Back-Translation (ES -> EN):** Take 1 tablet (0.5 mg) of clonazepam PO QHs. Use the magnifying glass with a brass base (not the silver one) to check the marked line before leaving and keep the amber bottle in the left drawer of the work table, away from the moisture of the ultrasonic cleaner.
- **Checks & Scores:** Numbers/doses: OK (1, 0.5) | Negations: OK (preserved) | Drug names: OK (none) | Length: OK (1.05x) | Meaning match: 90.3%
- **Detailed Layer 2:** back-trans=90.3%, ref-ES=N/A, cross-EN/ES=75.9%, chrF=N/A

### [PASS] `07`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (92.4%).

- **Original (EN):** Albuterol HFA 90 mcg/actuation, 2 puffs via valved holding chamber 20 minutes before surface warm-up swims. Never use the rescue inhaler during static apnea intervals, and rinse your mouth with fresh water—not chlorinated pool water—immediately after each puff.
- **Patient Translation (ES):** 90 mcg/acción de albuterol HFA, 2 inhalaciones a través de una cámara de retención con válvula 20 minutos antes de nadar durante el calentamiento de la superficie. Nunca use el inhalador de rescate durante los intervalos de apnea estática y enjuáguese la boca con agua dulce (no con agua de piscina clorada) inmediatamente después de cada inhalación.
- **Back-Translation (ES -> EN):** 90 mcg/action of Albuterol HFA, 2 inhalations through a valved holding chamber 20 minutes before swimming during surface heating. Never use the rescue inhaler during static apnea intervals and rinse your mouth with fresh water (not chlorinated pool water) immediately after each inhalation.
- **Checks & Scores:** Numbers/doses: OK (90, 2, 20) | Negations: OK (preserved) | Drug names: OK (HFA) | Length: OK (1.34x) | Meaning match: 92.4%
- **Detailed Layer 2:** back-trans=92.4%, ref-ES=N/A, cross-EN/ES=72.2%, chrF=N/A

### [PASS] `20`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (92.5%).

- **Original (EN):** Triamterene/hydrochlorothiazide 37.5/25 mg PO qAM, paired with a strict 1,500 mg daily sodium ceiling (avoid pickled herring and canned chowder). Keep meclizine 25 mg chewables in your coat pocket during spiral-staircase lamp inspections, and descend immediately if unilateral tinnitus pitches upward.
- **Patient Translation (ES):** 37,5/25 mg de triamtereno/hidroclorotiazida por vía oral, combinados con un límite estricto de sodio diario de 1500 mg (evite el arenque en escabeche y la sopa enlatada). Mantenga los comprimidos masticables de 25 mg de meclizina en el bolsillo del abrigo cuando inspeccione la lámpara de una escalera en espiral, y descienda inmediatamente si el tinnitus unilateral se intensifica hacia arriba.
- **Back-Translation (ES -> EN):** 37.5/25 mg of triamterene/hydrochlorothiazide taken orally, combined with a strict daily sodium limit of 1500 mg (avoid pickled herring and canned soup). Keep the 25 mg meclizine chewable tablets in your coat pocket when inspecting the lamp on a spiral staircase, and descend immediately if the unilateral tinnitus intensifies upwards.
- **Checks & Scores:** Numbers/doses: OK (37.5, 25, 1500) | Negations: OK (none) | Drug names: OK (none) | Length: OK (1.31x) | Meaning match: 92.5%
- **Detailed Layer 2:** back-trans=92.5%, ref-ES=N/A, cross-EN/ES=76.0%, chrF=N/A

### [PASS] `11`

**Verdict:** PASS - Ready for patient — All clinical safety checks passed and meaning match is high (95.6%).

- **Original (EN):** Nifedipine ER 30 mg PO qAM; do not take with grapefruit juice. Wear the battery-heated fingerless merino liners during pedal-board rehearsals in the unheated sanctuary, and check your radial pulse for 60 full seconds before taking your apixaban 5 mg evening dose.
- **Patient Translation (ES):** Nifedipina ER 30 mg PO QAm; no tomar con zumo de pomelo. Póngase los forros de merino sin dedos calentados a pilas durante los ensayos sobre pedales en el santuario sin calefacción y compruebe su pulso radial durante 60 segundos completos antes de tomar su dosis vespertina de 5 mg de apixabán.
- **Back-Translation (ES -> EN):** Nifedipine ER 30 mg PO QAm; do not take with grapefruit juice. Put on battery-heated fingerless merino liners during pedal tests in the unheated sanctuary and check your radial pulse for a full 60 seconds before taking your afternoon dose of 5 mg of apixaban.
- **Checks & Scores:** Numbers/doses: OK (30, 60, 5) | Negations: OK (preserved) | Drug names: OK (none) | Length: OK (1.12x) | Meaning match: 95.6%
- **Detailed Layer 2:** back-trans=95.6%, ref-ES=N/A, cross-EN/ES=74.0%, chrF=N/A

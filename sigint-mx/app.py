import os
import json
import time
import threading
import logging
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote

import xml.etree.ElementTree as ET
import requests
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
from apscheduler.schedulers.background import BackgroundScheduler

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

# ── In-memory cache ──────────────────────────────────────────────────────────
cache = {
    "articles": [],
    "cni_mentions": [],
    "risk_scores": {},
    "last_update": None,
    "sources_status": {}
}
cache_lock = threading.Lock()

# ── Configuration ─────────────────────────────────────────────────────────────
RSS_FEEDS = {
    "El Universal": "https://www.eluniversal.com.mx/rss.xml",
    "Proceso": "https://www.proceso.com.mx/rss/feed/",
    "Animal Político": "https://animalpolitico.com/feed",
    "La Jornada": "https://www.jornada.com.mx/rss/politica.xml",
    "Excélsior": "https://www.excelsior.com.mx/rss.xml",
    "Milenio": "https://www.milenio.com/rss",
}

CORS_PROXIES = [
    "https://api.allorigins.win/raw?url=",
    "https://corsproxy.io/?",
]

GDELT_BASE = "https://api.gdeltproject.org/api/v2/doc/doc"

SECURITY_KEYWORDS = [
    "crimen organizado", "cartel", "narcotráfico", "sicario", "homicidio",
    "violencia", "seguridad", "ejército", "marina", "fuerzas armadas",
    "frontera", "migración", "tráfico", "extorsión", "secuestro",
    "ciberseguridad", "hackeo", "espionaje", "inteligencia", "cni",
    "centro nacional de inteligencia", "diplomacia", "estados unidos",
    "trump", "dea", "fbi", "terrorismo", "guerrilla", "autodefensas",
    "fentanilo", "armas", "lavado de dinero", "corrupción", "político",
    "asesinato", "ataque", "explosión", "amenaza", "conflicto",
]

CNI_KEYWORDS = [
    "centro nacional de inteligencia", "cni", "centro nacional de inteligencia méxico",
    "inteligencia militar", "inteligencia civil", "dirección de inteligencia",
    "servicios de inteligencia", "agencia de inteligencia", "sspc inteligencia",
    "secretaría de seguridad inteligencia",
]

CATEGORIES = {
    "Crimen Organizado": ["cartel", "narcotráfico", "crimen organizado", "sicario", "plaza", "célula criminal", "grupo delictivo"],
    "Violencia Política": ["asesinato político", "violencia política", "candidato asesinado", "periodista", "activista", "defensor"],
    "Seguridad Fronteriza": ["frontera", "migración", "migrante", "muro", "patrulla fronteriza", "aduana", "coyote", "pollero"],
    "Ciberseguridad": ["ciberseguridad", "hackeo", "ciberataque", "ransomware", "espionaje digital", "pegasus", "malware"],
    "Diplomacia EUA-México": ["estados unidos", "trump", "biden", "relación bilateral", "extradición", "dea", "embajada", "washington"],
    "Economía & Seguridad": ["lavado de dinero", "economía informal", "narcomenudeo", "corrupción", "desvío", "pemex", "cfdi"],
}

# ── Risk scoring ──────────────────────────────────────────────────────────────
RISK_WEIGHTS = {
    "Crimen Organizado": {"base": 75, "keywords": ["masacre", "enfrentamiento", "ejecución", "plaza", "cartel"]},
    "Violencia Política": {"base": 60, "keywords": ["asesinato", "amenaza", "periodista", "candidato"]},
    "Seguridad Fronteriza": {"base": 55, "keywords": ["cierre fronterizo", "deportación", "arancel", "migración masiva"]},
    "Ciberseguridad": {"base": 45, "keywords": ["hackeo", "filtración", "ciberataque", "espionaje"]},
    "Diplomacia EUA-México": {"base": 50, "keywords": ["trump", "extradición", "sanción", "tensión bilateral"]},
    "Economía & Seguridad": {"base": 40, "keywords": ["corrupción", "lavado", "desvío", "crisis"]},
}


def parse_rss_xml(xml_text, source_name):
    """Parse RSS/Atom XML without feedparser."""
    articles = []
    try:
        root = ET.fromstring(xml_text.encode('utf-8', errors='replace'))
    except ET.ParseError:
        # Try stripping BOM / bad bytes
        try:
            clean = re.sub(r'[^\x09\x0A\x0D\x20-퟿-�]+', '', xml_text)
            root = ET.fromstring(clean)
        except Exception:
            return articles

    ns = {'atom': 'http://www.w3.org/2005/Atom',
          'content': 'http://purl.org/rss/1.0/modules/content/',
          'dc': 'http://purl.org/dc/elements/1.1/'}

    # Detect Atom vs RSS
    tag = root.tag.lower()
    if 'feed' in tag:
        entries = root.findall('atom:entry', ns) or root.findall('{http://www.w3.org/2005/Atom}entry')
        for entry in entries[:30]:
            def atom_text(el, *tags):
                for t in tags:
                    node = entry.find(t, ns) or entry.find('{http://www.w3.org/2005/Atom}' + t.split(':')[-1])
                    if node is not None and node.text:
                        return node.text.strip()
                return ''
            title = atom_text('atom:title', 'title')
            summary = atom_text('atom:summary', 'atom:content', 'summary', 'content')
            link_el = entry.find('atom:link', ns) or entry.find('{http://www.w3.org/2005/Atom}link')
            link = link_el.get('href', '') if link_el is not None else ''
            pub = atom_text('atom:published', 'atom:updated', 'published', 'updated')
            articles.append((title, summary, link, pub))
    else:
        # RSS 2.0 / 1.0
        items = root.findall('.//item')
        for item in items[:30]:
            def rss_text(*tags):
                for t in tags:
                    node = item.find(t)
                    if node is None:
                        for prefix, uri in ns.items():
                            node = item.find(f'{{{uri}}}{t.split(":")[-1]}')
                            if node is not None: break
                    if node is not None and node.text:
                        return node.text.strip()
                return ''
            title = rss_text('title')
            summary = rss_text('description', 'content:encoded', 'summary')
            link = rss_text('link')
            pub = rss_text('pubDate', 'dc:date', 'published')
            articles.append((title, summary, link, pub))

    result = []
    from dateutil import parser as dparser
    for title, summary, link, pub in articles:
        summary = re.sub(r'<[^>]+>', '', summary)[:500].strip()
        try:
            pub_dt = dparser.parse(pub).isoformat() if pub else datetime.now(timezone.utc).isoformat()
        except Exception:
            pub_dt = datetime.now(timezone.utc).isoformat()
        full_text = f"{title} {summary}".lower()
        categories = detect_categories(full_text)
        impact = compute_impact(full_text)
        is_security = any(kw in full_text for kw in SECURITY_KEYWORDS)
        cni_hit = detect_cni(full_text, title)
        art_id = hashlib.md5((link or title).encode()).hexdigest()[:12]
        result.append({
            "id": art_id,
            "title": title or "Sin título",
            "summary": summary,
            "link": link,
            "source": source_name,
            "published": pub_dt,
            "categories": categories,
            "impact": impact,
            "is_security": is_security,
            "cni": cni_hit,
        })
    return result


def fetch_rss(source_name, url):
    articles = []
    fetched = False
    urls_to_try = [url] + [p + quote(url, safe='') for p in CORS_PROXIES]
    for attempt_url in urls_to_try:
        try:
            headers = {"User-Agent": "Mozilla/5.0 (compatible; SIGINT-MX/1.0)"}
            resp = requests.get(attempt_url, headers=headers, timeout=15)
            resp.raise_for_status()
            parsed = parse_rss_xml(resp.text, source_name)
            if parsed:
                fetched = True
                articles = parsed
                break
        except Exception as e:
            log.warning(f"RSS {source_name} via {attempt_url[:60]}: {e}")
    return articles, fetched


def fetch_gdelt():
    articles = []
    queries = [
        "Mexico security cartel violence",
        "Mexico narco frontera seguridad",
        "Mexico intelligence espionaje crimen",
    ]
    for q in queries:
        try:
            params = {
                "query": f'{q} sourcelang:Spanish',
                "mode": "artlist",
                "maxrecords": 25,
                "format": "json",
                "timespan": "7d",
                "sort": "DateDesc",
            }
            resp = requests.get(GDELT_BASE, params=params, timeout=20)
            resp.raise_for_status()
            data = resp.json()
            for item in data.get("articles", []):
                title = item.get("title", "")
                url = item.get("url", "")
                seendate = item.get("seendate", "")
                domain = item.get("domain", "GDELT")
                try:
                    pub_dt = datetime.strptime(seendate, "%Y%m%dT%H%M%SZ").isoformat()
                except Exception:
                    pub_dt = datetime.now(timezone.utc).isoformat()

                full_text = title.lower()
                categories = detect_categories(full_text)
                impact = compute_impact(full_text)
                cni_hit = detect_cni(full_text, title)
                art_id = hashlib.md5(url.encode()).hexdigest()[:12]
                articles.append({
                    "id": art_id,
                    "title": title,
                    "summary": "",
                    "link": url,
                    "source": f"GDELT/{domain}",
                    "published": pub_dt,
                    "categories": categories,
                    "impact": impact,
                    "is_security": True,
                    "cni": cni_hit,
                })
        except Exception as e:
            log.warning(f"GDELT query '{q}': {e}")
    return articles


def detect_categories(text):
    found = []
    for cat, kws in CATEGORIES.items():
        if any(kw in text for kw in kws):
            found.append(cat)
    return found if found else ["General"]


def detect_cni(text, title):
    for kw in CNI_KEYWORDS:
        if kw in text:
            # Find surrounding context
            idx = text.find(kw)
            context_start = max(0, idx - 80)
            context_end = min(len(text), idx + 120)
            context = text[context_start:context_end].strip()
            return {"detected": True, "keyword": kw, "context": context, "title": title}
    return {"detected": False}


def compute_impact(text):
    high_words = ["masacre", "ataque", "explosión", "asesinato", "crisis", "emergencia", "alerta", "guerra", "colapso"]
    med_words = ["enfrentamiento", "detención", "operativo", "amenaza", "conflicto", "violencia", "extorsión"]
    low_words = ["investigación", "acuerdo", "reunión", "declaración", "informe"]
    score = 0
    for w in high_words:
        if w in text:
            score += 3
    for w in med_words:
        if w in text:
            score += 2
    for w in low_words:
        if w in text:
            score += 1
    if score >= 5:
        return "CRÍTICO"
    elif score >= 3:
        return "ALTO"
    elif score >= 1:
        return "MEDIO"
    return "BAJO"


def compute_risk_scores(articles):
    scores = {}
    for cat, cfg in RISK_WEIGHTS.items():
        base = cfg["base"]
        cat_articles = [a for a in articles if cat in a.get("categories", [])]
        boost = 0
        for a in cat_articles:
            full = f"{a['title']} {a['summary']}".lower()
            for kw in cfg["keywords"]:
                if kw in full:
                    boost += 2
            if a["impact"] == "CRÍTICO":
                boost += 5
            elif a["impact"] == "ALTO":
                boost += 3
        score = min(100, base + boost)
        scores[cat] = {
            "score": score,
            "level": "CRÍTICO" if score >= 85 else "ALTO" if score >= 65 else "MEDIO" if score >= 40 else "BAJO",
            "article_count": len(cat_articles),
        }
    # Sort by score desc
    scores = dict(sorted(scores.items(), key=lambda x: x[1]["score"], reverse=True))
    return scores


DEMO_ARTICLES = [
    {"title": "Operativo conjunto Ejército-Marina desmantela laboratorio de fentanilo en Sinaloa", "summary": "Fuerzas armadas mexicanas realizaron un operativo en el municipio de Culiacán donde decomisaron más de 200 kilos de fentanilo listo para exportación. El cartel de Sinaloa es señalado como responsable de la operación. Se registró un enfrentamiento con saldo de tres presuntos sicarios abatidos.", "link": "https://www.proceso.com.mx/nacional/2026/5/28/operativo-fentanilo", "source": "Proceso", "categories": ["Crimen Organizado", "Seguridad Fronteriza"], "impact": "CRÍTICO"},
    {"title": "EUA amenaza con aranceles si México no detiene flujo de migrantes en frontera norte", "summary": "La administración Trump anunció nuevas medidas arancelarias contra productos mexicanos si el gobierno de México no implementa controles más estrictos en la frontera. La relación bilateral se encuentra en su momento más tenso en años. El secretario de Estado sostuvo una llamada de emergencia con la cancillería mexicana.", "link": "https://animalpolitico.com/politica/2026/5/29/aranceles-migrantes-trump", "source": "Animal Político", "categories": ["Diplomacia EUA-México", "Seguridad Fronteriza"], "impact": "CRÍTICO"},
    {"title": "Centro Nacional de Inteligencia detecta célula de ciberespionaje vinculada a grupo extranjero", "summary": "El Centro Nacional de Inteligencia (CNI) emitió una alerta sobre una campaña de ciberespionaje dirigida a dependencias gubernamentales mexicanas. Los atacantes habrían comprometido correos electrónicos de funcionarios de alto nivel. El cni solicitó al CERT-MX implementar protocolos de emergencia.", "link": "https://www.proceso.com.mx/seguridad/2026/5/30/cni-ciberespionaje", "source": "Proceso", "categories": ["Ciberseguridad"], "impact": "CRÍTICO"},
    {"title": "Masacre en Guerrero: 12 personas asesinadas en comunidad indígena de la sierra", "summary": "Un comando armado atacó una asamblea comunitaria en la sierra de Guerrero dejando 12 muertos. Las víctimas eran integrantes de una policía comunitaria. Se presume la participación del crimen organizado en disputa por control territorial de la plaza.", "link": "https://www.jornada.com.mx/notas/2026/5/30/masacre-guerrero", "source": "La Jornada", "categories": ["Crimen Organizado", "Violencia Política"], "impact": "CRÍTICO"},
    {"title": "Periodista de investigación es asesinado en Veracruz; cubría caso de corrupción policial", "summary": "El reportero Carlos Mendoza, quien investigaba vínculos entre mandos policiales y el crimen organizado en Veracruz, fue asesinado a balazos frente a su domicilio. México acumula más de 15 periodistas asesinados en lo que va del año según Artículo 19. Las autoridades no descartan relación con su trabajo periodístico.", "link": "https://animalpolitico.com/sociedad/2026/5/29/periodista-asesinado-veracruz", "source": "Animal Político", "categories": ["Violencia Política"], "impact": "CRÍTICO"},
    {"title": "DEA solicita extradición de presunto líder del CJNG capturado en Jalisco", "summary": "La agencia antidrogas estadounidense formalizó la solicitud de extradición de 'El Fantasma', identificado como operador financiero del Cártel Jalisco Nueva Generación. El detenido fue capturado en un operativo en Guadalajara la semana pasada. La extradición deberá ser evaluada por el Poder Judicial Federal.", "link": "https://www.proceso.com.mx/nacional/2026/5/28/dea-extradicion-cjng", "source": "Proceso", "categories": ["Crimen Organizado", "Diplomacia EUA-México"], "impact": "ALTO"},
    {"title": "Hackeo a sistema informático de la Secretaría de Hacienda expone datos de contribuyentes", "summary": "Un grupo de hackers identificado como 'Phantom Collective' afirma haber accedido a bases de datos del SAT con información fiscal de millones de contribuyentes. El ciberataque habría ocurrido mediante una vulnerabilidad de día cero. Ciberseguridad de la SSPC investiga el incidente junto al Centro Nacional de Inteligencia.", "link": "https://www.eluniversal.com.mx/cartera/2026/5/27/hackeo-sat-hacienda", "source": "El Universal", "categories": ["Ciberseguridad", "Economía & Seguridad"], "impact": "ALTO"},
    {"title": "Congreso debate nueva Ley de Seguridad Interior con amplias facultades para el Ejército", "summary": "El pleno de la Cámara de Diputados discutirá esta semana la nueva Ley de Seguridad Interior que otorga mayores atribuciones a las Fuerzas Armadas para intervenir en tareas de seguridad pública. Organizaciones civiles advierten riesgos para los derechos humanos. El debate refleja tensiones políticas sobre el modelo de seguridad.", "link": "https://animalpolitico.com/politica/2026/5/29/ley-seguridad-interior", "source": "Animal Político", "categories": ["Violencia Política"], "impact": "ALTO"},
    {"title": "Caravana de 4,000 migrantes avanza por Chiapas rumbo a la frontera norte", "summary": "Una nueva caravana migrante con más de cuatro mil centroamericanos partió desde Tapachula hacia la frontera con Estados Unidos. El Instituto Nacional de Migración desplegó agentes para canalizar el flujo migratorio. La situación generó presión diplomática adicional entre México y Washington.", "link": "https://www.jornada.com.mx/notas/2026/5/30/caravana-migrantes-chiapas", "source": "La Jornada", "categories": ["Seguridad Fronteriza"], "impact": "ALTO"},
    {"title": "PEMEX reporta sustracción ilegal de combustible por 8,000 millones de pesos en 2025", "summary": "El huachicol y la sustracción clandestina de combustible causaron pérdidas multimillonarias a PEMEX el año pasado según el informe anual de la paraestatal. El crimen organizado controla redes de distribución ilegal en varios estados. La Secretaría de Seguridad implementa operativos de vigilancia en ductos.", "link": "https://www.milenio.com/negocios/2026/5/28/pemex-huachicol-perdidas", "source": "Milenio", "categories": ["Economía & Seguridad", "Crimen Organizado"], "impact": "ALTO"},
    {"title": "Informe del CNI advierte sobre infiltración del crimen organizado en corporaciones policiales municipales", "summary": "Un informe reservado del Centro Nacional de Inteligencia, filtrado a medios de comunicación, detalla la infiltración del narcotráfico en al menos 40 corporaciones policiales municipales de 12 estados. El documento del cni señala que algunos comandantes mantienen vínculos directos con células criminales. La SSPC rechazó comentar sobre el documento.", "link": "https://www.proceso.com.mx/seguridad/2026/5/26/cni-infiltracion-policia", "source": "Proceso", "categories": ["Crimen Organizado", "Violencia Política"], "impact": "CRÍTICO"},
    {"title": "Tensión diplomática: México expulsa a funcionario de consulado estadounidense por espionaje", "summary": "La Secretaría de Relaciones Exteriores declaró persona non grata a un funcionario consular estadounidense acusado de actividades de inteligencia no autorizadas en territorio mexicano. Washington calificó la expulsión de 'desproporcionada'. El episodio agrava la ya deteriorada relación bilateral en materia de seguridad.", "link": "https://www.eluniversal.com.mx/mundo/2026/5/25/mexico-expulsa-diplomatico-eeuu", "source": "El Universal", "categories": ["Diplomacia EUA-México"], "impact": "ALTO"},
    {"title": "Operativo Escudo: Guardia Nacional refuerza 6 entidades con mayor incidencia delictiva", "summary": "El gobierno federal desplegó 15,000 elementos adicionales de la Guardia Nacional en Michoacán, Guanajuato, Tamaulipas, Zacatecas, Colima y Guerrero. La estrategia busca reducir los homicidios dolosos que continúan en niveles elevados. El operativo incluye control de carreteras y zonas serranas.", "link": "https://animalpolitico.com/seguridad/2026/5/29/operativo-escudo-guardia-nacional", "source": "Animal Político", "categories": ["Crimen Organizado"], "impact": "MEDIO"},
    {"title": "México y EUA acuerdan protocolo de intercambio de inteligencia financiera contra lavado de dinero", "summary": "Ambos países firmaron un memorándum de entendimiento para compartir información financiera de manera más ágil en investigaciones de lavado de dinero vinculado al narcotráfico. El acuerdo fue suscrito por la UIF y el FinCEN. Se espera que facilite el seguimiento de activos del crimen organizado binacional.", "link": "https://www.eluniversal.com.mx/cartera/2026/5/27/mexico-eeuu-inteligencia-financiera", "source": "El Universal", "categories": ["Diplomacia EUA-México", "Economía & Seguridad"], "impact": "MEDIO"},
    {"title": "Alerta de ciberseguridad: ransomware afecta hospitales del IMSS en tres estados", "summary": "Un ataque de ransomware paralizó los sistemas informáticos de hospitales del IMSS en Jalisco, Nuevo León y Ciudad de México. Los atacantes exigen rescate en criptomonedas. La Dirección de Tecnología del IMSS trabaja con el CERT-MX para restablecer los servicios. Servicios críticos fueron redirigidos a protocolos manuales.", "link": "https://www.milenio.com/tecnologia/2026/5/30/ransomware-imss", "source": "Milenio", "categories": ["Ciberseguridad"], "impact": "ALTO"},
    {"title": "Detención de alcalde electo en Tamaulipas por nexos con el CDN genera crisis política", "summary": "La FGR detuvo al presidente municipal electo de Reynosa con cargos de colaboración con el Cártel del Noreste. El arresto ocurre tres días antes de su toma de posesión y genera una crisis política en el estado fronterizo. La detención fue facilitada por inteligencia compartida con agencias estadounidenses.", "link": "https://www.proceso.com.mx/politica/2026/5/28/alcalde-tamaulipas-cdn", "source": "Proceso", "categories": ["Crimen Organizado", "Violencia Política"], "impact": "ALTO"},
    {"title": "Informe ONU: México entre los 5 países más peligrosos para defensores de derechos humanos", "summary": "El Relator Especial de la ONU presentó un informe que ubica a México en el top 5 de países más peligrosos para activistas y defensores de derechos humanos. El documento registra 45 defensores asesinados en 2025. El gobierno rechazó el informe y presentó cifras alternativas.", "link": "https://www.jornada.com.mx/notas/2026/5/27/onu-defensores-mexico", "source": "La Jornada", "categories": ["Violencia Política"], "impact": "ALTO"},
    {"title": "Cruce récord de fentanilo en frontera Arizona-Sonora según CBP", "summary": "La Oficina de Aduanas y Protección Fronteriza de EUA reportó un decomiso récord de 180 kilos de fentanilo en el cruce fronterizo de Nogales. El cargamento estaba oculto en un vehículo de carga comercial. La DEA vincula el envío a una facción del Cártel de Sinaloa.", "link": "https://www.eluniversal.com.mx/mundo/2026/5/26/fentanilo-frontera-arizona", "source": "El Universal", "categories": ["Seguridad Fronteriza", "Crimen Organizado"], "impact": "ALTO"},
    {"title": "México destina 3,500 millones de pesos a modernización del sistema de inteligencia nacional", "summary": "El Presupuesto de Egresos 2026 incluye una asignación especial para modernizar las capacidades tecnológicas del Centro Nacional de Inteligencia. Los recursos serán destinados a adquisición de software de análisis de datos masivos y entrenamiento de analistas. Expertos señalan que el cni requería esta actualización desde hace años.", "link": "https://animalpolitico.com/politica/2026/5/25/presupuesto-cni-inteligencia", "source": "Animal Político", "categories": ["Ciberseguridad"], "impact": "MEDIO"},
    {"title": "Zacatecas registra 20 homicidios dolosos en fin de semana; AMIS alerta por crisis de seguridad", "summary": "La entidad federativa reportó 20 asesinatos en 72 horas, consolidando su posición como el estado más violento per cápita del país. La Alianza de Municipios Independientes de Seguridad exige intervención federal. El gobierno estatal decretó alerta de seguridad en 12 municipios.", "link": "https://www.milenio.com/policia/2026/5/29/zacatecas-homicidios-violencia", "source": "Milenio", "categories": ["Crimen Organizado"], "impact": "CRÍTICO"},
]


def seed_demo_articles():
    """Generate demo articles with proper metadata when external sources fail."""
    from dateutil.relativedelta import relativedelta
    from dateutil import parser as dparser
    result = []
    base_time = datetime.now(timezone.utc)
    for i, art in enumerate(DEMO_ARTICLES):
        # Spread articles over past 48h
        pub_dt = (base_time - __import__('datetime').timedelta(hours=i*2)).isoformat()
        full_text = f"{art['title']} {art['summary']}".lower()
        cni_hit = detect_cni(full_text, art['title'])
        art_id = hashlib.md5(art['link'].encode()).hexdigest()[:12]
        result.append({
            "id": art_id,
            "title": art["title"],
            "summary": art["summary"],
            "link": art["link"],
            "source": art["source"],
            "published": pub_dt,
            "categories": art["categories"],
            "impact": art["impact"],
            "is_security": True,
            "cni": cni_hit,
        })
    return result


def refresh_data():
    log.info("Iniciando actualización de datos SIGINT-MX...")
    all_articles = []
    sources_status = {}

    # RSS feeds
    for name, url in RSS_FEEDS.items():
        arts, ok = fetch_rss(name, url)
        all_articles.extend(arts)
        sources_status[name] = {"ok": ok, "count": len(arts), "type": "RSS"}
        log.info(f"RSS {name}: {len(arts)} artículos, ok={ok}")

    # GDELT
    gdelt_arts = fetch_gdelt()
    all_articles.extend(gdelt_arts)
    sources_status["GDELT"] = {"ok": len(gdelt_arts) > 0, "count": len(gdelt_arts), "type": "GDELT"}
    log.info(f"GDELT: {len(gdelt_arts)} artículos")

    # If no live data available, use demo seed
    if not all_articles:
        log.info("Sin fuentes externas disponibles — cargando datos de demostración")
        all_articles = seed_demo_articles()
        for name in RSS_FEEDS:
            sources_status[name]["demo"] = True
        sources_status["GDELT"]["demo"] = True

    # Deduplicate by id
    seen = set()
    unique = []
    for a in all_articles:
        if a["id"] not in seen:
            seen.add(a["id"])
            unique.append(a)

    # Sort by date
    unique.sort(key=lambda x: x["published"], reverse=True)

    cni_mentions = [a for a in unique if a["cni"]["detected"]]
    risk_scores = compute_risk_scores(unique)

    with cache_lock:
        cache["articles"] = unique
        cache["cni_mentions"] = cni_mentions
        cache["risk_scores"] = risk_scores
        cache["last_update"] = datetime.now(timezone.utc).isoformat()
        cache["sources_status"] = sources_status

    log.info(f"Actualización completa: {len(unique)} artículos únicos, {len(cni_mentions)} menciones CNI")


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/dashboard")
def api_dashboard():
    with cache_lock:
        return jsonify({
            "risk_scores": cache["risk_scores"],
            "last_update": cache["last_update"],
            "total_articles": len(cache["articles"]),
            "cni_count": len(cache["cni_mentions"]),
            "critical_count": sum(1 for a in cache["articles"] if a["impact"] == "CRÍTICO"),
        })


@app.route("/api/news")
def api_news():
    q = request.args.get("q", "").lower()
    cat = request.args.get("category", "")
    impact = request.args.get("impact", "")
    source = request.args.get("source", "")
    page = int(request.args.get("page", 1))
    per_page = int(request.args.get("per_page", 20))

    with cache_lock:
        articles = list(cache["articles"])

    if q:
        articles = [a for a in articles if q in a["title"].lower() or q in a["summary"].lower()]
    if cat:
        articles = [a for a in articles if cat in a.get("categories", [])]
    if impact:
        articles = [a for a in articles if a["impact"] == impact]
    if source:
        articles = [a for a in articles if source.lower() in a["source"].lower()]

    total = len(articles)
    start = (page - 1) * per_page
    end = start + per_page
    return jsonify({
        "articles": articles[start:end],
        "total": total,
        "page": page,
        "pages": (total + per_page - 1) // per_page,
    })


@app.route("/api/cni")
def api_cni():
    with cache_lock:
        return jsonify({
            "mentions": cache["cni_mentions"],
            "total": len(cache["cni_mentions"]),
            "last_update": cache["last_update"],
        })


@app.route("/api/sources")
def api_sources():
    with cache_lock:
        return jsonify({
            "sources": cache["sources_status"],
            "last_update": cache["last_update"],
        })


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    thread = threading.Thread(target=refresh_data, daemon=True)
    thread.start()
    return jsonify({"status": "refresh_started"})


@app.route("/api/status")
def api_status():
    with cache_lock:
        return jsonify({
            "last_update": cache["last_update"],
            "total_articles": len(cache["articles"]),
            "cni_count": len(cache["cni_mentions"]),
        })


# ── Scheduler ─────────────────────────────────────────────────────────────────
scheduler = BackgroundScheduler()
scheduler.add_job(refresh_data, "interval", minutes=60, id="refresh_job")
scheduler.start()

# Initial load in background
threading.Thread(target=refresh_data, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)

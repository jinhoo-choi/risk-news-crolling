"""Reject recognisable extraction failures; this is not a fact/attribution check."""
import json
import re


def body_quality(text):
    """Keep the source unchanged and return (status, diagnostic reason)."""
    if not any(c.isalnum() for c in text):
        return 'missing', 'body_text_missing'
    # A standalone human check can pass the English sentence test below.
    if re.fullmatch(r'(?:please\s+)?(?:verify|prove)\s+(?:that\s+)?you\s+are\s+human[.!?]?',
                    text.strip(), re.I):
        return 'unreadable', 'body_no_article_prose'
    # Observed publisher tip-board extraction: its prose is not the article.
    # Match the table header and repeated statuses, not an article mentioning it.
    if (re.search(r'^\s*단박제보(?:\s+단박제보)?\s+제목\s+작성자\s+날짜\s+결과', text)
            and len(re.findall(r'단박접수|추가자료요청|게시완료', text)) >= 3):
        return 'unreadable', 'body_tip_board_listing'
    # UTF-8/CP949 decoded as Latin-1, or replacement characters, are not prose.
    latin = len(re.findall(r'[\u0080-\u00ff]', text))
    hangul = len(re.findall(r'[가-힣]', text))
    if (text.count('\ufffd') >= 3 or (latin >= 12 and latin > hangul * 2)):
        return 'unreadable', 'body_encoding_corrupt'
    # Do not let a related headline or a copyright sentence certify the article.
    prose = re.split(
        r'이데일리 추천 뉴스|당신을 위한 맞춤 뉴스|놓친 뉴스와 그 맥락까지|'
        r'관련\s*기사|실시간 주요뉴스|여러분의 제보가|저작권자|ⓒ|'
        r'무단\s*전재|Copyright\b', text, maxsplit=1, flags=re.I)[0]
    # Some FNTIMES extracts end with a repeated headline and copyright
    # banner. The only complete sentence is the credited photo caption.
    article, banner, _ = prose.partition('데일리 금융경제뉴스 FNTIMES')
    if (banner and '기사입력' in article
            and re.search(r'있다\.\s*/\s*사진\s*제공\s*=', article)
            and len(re.findall(r'[가-힣A-Za-z][.!?。](?=\s|$|["”’])', article)) == 1):
        return 'unreadable', 'body_caption_only'
    summary = re.search(r"자동으로 줄인|세 줄 요약|세줄 요약", prose)
    if summary:
        prose = prose[:summary.start()]
    if (len(prose) < 180 and re.search(r'딜링룸|현황판|전경|모습', prose)
            and len(re.findall(r'[가-힣]다[.!?。]', prose)) <= 1
            and re.search(r'ⓒ|사진\s*[=:]|사진\s*제공|연합뉴스|제공\s*[:=]', text)):
        return 'unreadable', 'body_caption_only'
    # Require article prose, not a byline, date, caption, menu, or headline list.
    korean = re.search(r'[가-힣]다[.!?。](?:\s|$|[\"”’])', prose)
    english = re.search(r'(?:\b[A-Za-z][A-Za-z\'-]*\b[ ,;:\-]+){4,}'
                        r'[A-Za-z][A-Za-z\'-]*[.!?](?:\s|$)', prose)
    if not korean and not english:
        return 'unreadable', 'body_summary_only' if summary else 'body_no_article_prose'
    return 'verified', 'body_prose_present'


def structured_body(soup, url):
    """Read publisher JSON-LD only for the article explicitly bound to this URL."""
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.get_text())
        except (ValueError, TypeError, RecursionError):
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if isinstance(node.get('@graph'), list):
                nodes.extend(node['@graph'])
            if node.get('@type') not in ('Article', 'NewsArticle'):
                continue
            page = node.get('mainEntityOfPage') or node.get('url')
            if isinstance(page, dict):
                page = page.get('@id')
            text = node.get('articleBody')
            if (page == url and isinstance(text, str) and '<' not in text
                    and body_quality(text.strip()[:12000])[0] == 'verified'):
                return text.strip()
    return ''


def _medical_teasers_only(text, title):
    """Four clipped Kookje teasers can each contain complete sentences."""
    bylines = list(re.finditer(
        r'(?<!\S)[가-힣]{2,4}\s+[가-힣]{1,15}(?:병원|의원)\s+'
        r'(?:[가-힣]{1,10}센터\s+)?(?:병원장|소장|과장|원장)(?=\s|\()', text))
    if len(bylines) != 4 or bylines[0].start() != 0:
        return False
    # Keep longer blocks and complete endings, which may contain real prose.
    ends = [m.start() for m in bylines[1:]] + [len(text)]
    for match, end in zip(bylines, ends):
        fragment = text[match.end():end].rstrip()
        if not (0 < len(fragment) <= 200 and fragment[-1].isalnum()):
            return False
    words = re.findall(r'[가-힣A-Za-z0-9]{2,}', title)
    return bool(words) and not any(word in text for word in words)


def collected_body_quality(text, url, title):
    """Check publisher-specific fallbacks only when collecting new source text."""
    status, reason = body_quality(text)
    if status != 'verified':
        return status, reason

    if re.match(r'https?://news\.kbs\.co\.kr/', url):
        # Popular links and player help contain complete Korean sentences.
        # Require both UI boundaries and preserve genuine prose between them.
        prefix = re.match(r'^\s*현재 관심이 높아지고 있는 키워드 입니다\.\s*'
                          r'읽어주기 기능은 [^.]{1,55}사용하실 수 있습니다\.', text)
        if prefix:
            middle, marker, footer = text[prefix.end():].partition('각 플랫폼에서 최근')
            if (marker and '많이 본 KBS 기사' in footer and footer.rstrip().endswith('동의하는 것으로 간주합니다.')
                    and '서비스 이용정책' in footer
                    and body_quality(middle)[0] != 'verified'):
                return 'unreadable', 'body_popular_links_only'

    if re.match(r'https?://(?:www\.)?kookje\.co\.kr/', url):
        if _medical_teasers_only(text, title):
            return 'unreadable', 'body_medical_columns_only'
        if (re.search(r'금감원|금융위|공정위|국세청', title)
                and not re.search(r'금융|금감원|공정위|공정거래|국세청|세무조사', text)
                and len(re.findall(r'(?:병원|한의원)\s+(?:부원장|대표원장|원장)', text)) >= 3):
            return 'unreadable', 'body_medical_columns_only'
    return status, reason

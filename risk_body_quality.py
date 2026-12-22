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

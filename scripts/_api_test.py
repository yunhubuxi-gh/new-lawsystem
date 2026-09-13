import sys, json
sys.path.insert(0, '.')
from fastapi.testclient import TestClient
from api.main import app

c = TestClient(app)
out = {}

# 1) 上传入库
with open('samples/fixture_laws_demo.txt', 'rb') as f:
    r = c.post('/api/kb/upload',
               files={'file': ('fixture_laws_demo.txt', f, 'text/plain')},
               data={'law_name': '中华人民共和国示例测试法', 'category': '民商事核心',
                     'revision': '测试夹具', 'effective_date': ''})
out['upload_status'] = r.status_code
j = r.json() if r.status_code == 200 else {}
out['upload_ok'] = j.get('ok')
out['upload_chunks'] = j.get('document', {}).get('chunk_count')
doc_id = j.get('document', {}).get('doc_id')
out['doc_id'] = doc_id

# 2) 清单
r = c.get('/api/kb/documents')
out['list_status'] = r.status_code
out['list_count'] = len(r.json().get('documents', []))

# 3) 检索测试
r = c.post('/api/kb/search-test', json={'query': '租赁合同 押金', 'top_k': 3})
sj = r.json()
out['search_status'] = r.status_code
out['search_hits'] = sj.get('hit_count')
out['search_top'] = [(e['law_name'], e['article_no'], e['score']) for e in sj.get('evidences', [])]

# 4) 检索不到时的提示
r = c.post('/api/kb/search-test', json={'query': '中华人民共和国证券法 内幕交易', 'top_k': 3})
out['search_nohit_msg'] = r.json().get('message')

# 5) 业务接口回归（模式E）
r = c.post('/api/qa', data={'question': '押金不退怎么办'})
out['biz_qa_status'] = r.status_code
out['biz_qa_mode'] = r.json().get('business_mode')

# 6) 删除
r = c.delete(f'/api/kb/documents/{doc_id}')
out['delete_status'] = r.status_code
out['delete_ok'] = r.json().get('ok')
r = c.get('/api/kb/documents')
out['list_after_delete'] = len(r.json().get('documents', []))

open('data/_api_test_out.json', 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1))
print('done')

import os, sys, json, unittest
from datetime import timedelta
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import scan_jobs as s

D = lambda n: (s.TODAY - timedelta(days=n)).isoformat()
EBS = 'Oracle EBS R12 functional consultant for Purchasing, Inventory, Order Management, P2P and O2C. 1-3 years experience. GST TDS.'


class Resp:
    def __init__(self, data): self.data = data; self.status_code = 200
    def json(self): return self.data


class T(unittest.TestCase):
    def setUp(self): s.DROPS.clear()

    def test_dates(self):
        self.assertEqual(s.parse_date('Posted 2 Days Ago'), s.TODAY - timedelta(days=2))
        self.assertEqual(s.parse_date('Posted Today'), s.TODAY)
        self.assertEqual(s.parse_date(D(1) + 'T10:00:00Z'), s.TODAY - timedelta(days=1))
        self.assertIsNone(s.parse_date('sometime'))

    def test_experience(self):
        self.assertEqual(s.min_experience('5-8 years of experience')[0], 5)
        self.assertEqual(s.min_experience('0-2 years')[0], 0)
        self.assertIsNone(s.min_experience('great job')[0])

    def test_build_keeps_good_job(self):
        r = s.build('Oracle EBS SCM Functional Consultant', 'Acme', 'Hyderabad, Telangana', EBS, [('Naukri', 'https://www.naukri.com/j/1')], D(1), 'Naukri')
        self.assertTrue(r and r['match_score'] > 60)

    def test_build_rejects(self):
        b = lambda **k: s.build(**{**dict(title='Oracle EBS SCM Functional Consultant', company='A', location='Pune', desc=EBS,
                                          links=[('x', 'https://a.com/1')], posted=D(1), source='x'), **k})
        self.assertIsNone(b(posted=D(5)))                                   # too old
        self.assertIsNone(b(posted=None))                                   # no date
        self.assertIsNone(b(title='Senior Oracle EBS SCM Consultant'))      # senior
        self.assertIsNone(b(title='Oracle EBS PL/SQL Developer'))           # technical
        self.assertIsNone(b(location='Texas, United States'))               # not India
        self.assertIsNone(b(desc='Oracle EBS SCM 6-9 years experience'))    # too senior
        self.assertIsNone(b(title='Java Functional Consultant', desc='Java Spring microservices, supply chain'))                 # not Oracle
        self.assertIsNone(b(links=[]))                                      # no link

    def test_merge_prefers_company_site(self):
        a = s.build('Oracle EBS SCM Functional Consultant', 'Acme', 'Hyderabad', EBS, [('Adzuna', 'https://www.adzuna.in/land/ad/1')], D(1), 'Adzuna')
        b = s.build('Oracle EBS SCM Functional Consultant', 'Acme', 'Hyderabad', EBS, [('LinkedIn', 'https://in.linkedin.com/jobs/view/9'), ('Acme', 'https://acme.com/careers/5')], D(2), 'LinkedIn')
        rows = s.merge([a, b])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['apply_url'], 'https://acme.com/careers/5')
        self.assertEqual([l['kind'] for l in rows[0]['apply_links']], [0, 1, 2])

    def test_adzuna_mock(self):
        os.environ['ADZUNA_APP_ID'] = os.environ['ADZUNA_APP_KEY'] = 'x'
        job = {'title': 'Oracle EBS SCM Functional Consultant', 'company': {'display_name': 'Acme'}, 'location': {'display_name': 'Hyderabad, Telangana'},
               'description': EBS, 'redirect_url': 'https://www.adzuna.in/land/ad/1', 'created': D(0) + 'T05:00:00Z'}
        with mock.patch.object(s, 'http', return_value=Resp({'results': [job]})):
            rows = s.adzuna()
        self.assertGreaterEqual(len(rows), 1)

    def test_jsearch_uses_direct_apply_option(self):
        os.environ['JSEARCH_API_KEY'] = 'x'
        job = {'job_title': 'Oracle EBS SCM Functional Consultant', 'employer_name': 'Acme', 'job_city': 'Hyderabad', 'job_country': 'IN',
               'job_description': EBS, 'job_posted_at_datetime_utc': D(1) + 'T00:00:00.000Z', 'job_publisher': 'LinkedIn',
               'apply_options': [{'publisher': 'LinkedIn', 'apply_link': 'https://in.linkedin.com/jobs/view/1'}, {'publisher': 'Acme Careers', 'apply_link': 'https://acme.com/c/1'}]}
        with mock.patch.object(s, 'http', return_value=Resp({'data': [job]})) as mocked_http:
            rows = s.merge(s.jsearch())
        self.assertEqual(rows[0]['apply_url'], 'https://acme.com/c/1')
        self.assertEqual(mocked_http.call_count, 1)  # one RapidAPI request per scan

    def test_greenhouse_and_lever_mock(self):
        gh = {'jobs': [{'title': 'Oracle EBS Functional Consultant', 'location': {'name': 'Bengaluru, India'}, 'absolute_url': 'https://boards.greenhouse.io/a/jobs/1',
                        'first_published': D(1) + 'T00:00:00Z', 'content': '&lt;p&gt;' + EBS + '&lt;/p&gt;'}]}
        with mock.patch.object(s, 'http', return_value=Resp(gh)):
            self.assertEqual(len(s.greenhouse({'greenhouse': [{'name': 'A', 'token': 'a'}]})), 1)
        lv = [{'text': 'Oracle EBS Functional Consultant', 'categories': {'location': 'Hyderabad'}, 'hostedUrl': 'https://jobs.lever.co/a/1',
               'createdAt': int((s.NOW - timedelta(days=1)).timestamp() * 1000), 'descriptionPlain': EBS}]
        with mock.patch.object(s, 'http', return_value=Resp(lv)):
            self.assertEqual(len(s.lever({'lever': [{'name': 'A', 'company': 'a'}]})), 1)

    def test_unknown_experience_is_retained(self):
        r = s.build('Oracle EBS SCM Functional Consultant', 'Acme', 'Pune, India',
                    'Oracle EBS SCM functional support for inventory and purchasing.',
                    [('Careers', 'https://acme.com/jobs/1')], D(0), 'Careers')
        self.assertIsNotNone(r)
        self.assertFalse(r['exp_known'])

    def test_error_message_has_no_key(self):
        with mock.patch('requests.request', return_value=mock.Mock(status_code=403)):
            with self.assertRaises(RuntimeError) as c: s.http('GET', 'https://x.com/?app_key=SECRET')
        self.assertNotIn('SECRET', str(c.exception))

if __name__ == '__main__': unittest.main()

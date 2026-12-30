"""Real Chromium fixture with in-memory synthetic data only. No Mac or live connection."""
import os,pathlib,unittest
from playwright.sync_api import sync_playwright
ROOT=pathlib.Path(__file__).parent
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p=sync_playwright().start()
        kwargs={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('BARKMONITOR_CHROMIUM'):kwargs['executable_path']=os.environ['BARKMONITOR_CHROMIUM']
        cls.browser=cls.p.chromium.launch(**kwargs)
    @classmethod
    def tearDownClass(cls):cls.browser.close();cls.p.stop()
    def setUp(self):
        self.page=self.browser.new_page(viewport={'width':390,'height':844})
        self.page.goto((ROOT/'fixture.html').as_uri())
        self.page.evaluate("""() => {
          window.now=1767100000000; window.stops=0;window.starts=0;
          window.snap={schema:1,origin:'local_live_capture',mic:{observed_ms:now,rms_dbfs:-40},listening_authorized:false,target_model_verified:true,protection_verified:true,confidence_calibrated:false,coverage_verified:false,screen:{status:'current',last_processed_watermark_frame:now*48,latest_class_end_frame:now*48,latest_class:'target_dog',confidence:.9,target_class_available:true,timestamp_basis:'independently_mapped_with_uncertainty',clock_uncertainty_frames:1,target_positive_frames:3600*48000,target_longest_candidate_span_frames:1800*48000,target_30min_candidate:true,target_60min_candidate:true,target_hourly_positive_frames:[3600*48000,...Array(23).fill(0)],full_24h_coverage_verified:false,capture_to_classification_ms:null}};
          window.bind=LivePanels.bind(document,async()=>window.snap,()=>window.now,async()=>{starts++;return {stop(){stops++}}});
        }""")
        self.page.wait_for_function("document.getElementById('mic').textContent==='-40.0 dBFS'")
    def tearDown(self):self.page.close()
    def text(self,id):return self.page.locator('#'+id).inner_text()
    def mutate(self,s):self.page.evaluate(s);self.page.evaluate("bind.render()")
    def test_current_provisional_and_no_faked_confidence(self):
        self.assertEqual(self.text('classification'),'Target dog');self.assertEqual(self.text('confidence'),'—')
        self.assertEqual(self.text('continuous'),'00:30:00');self.assertEqual(self.text('intermittent'),'01:00:00')
        self.assertIn('incomplete coverage',self.text('activity'));self.assertTrue(self.page.locator('#candidate').is_visible())
        self.assertTrue(self.page.locator('#listen').is_disabled())
    def test_stale_refresh_age(self):
        self.page.evaluate('now+=11000');self.page.wait_for_function("document.getElementById('continuous').textContent==='—'",timeout=2500)
        self.assertIn('stale',self.text('status').lower());self.assertTrue(self.page.locator('#candidate').is_hidden())
    def test_actual_v05_no_identity_or_duration(self):
        self.mutate("snap.screen.target_class_available=false;snap.screen.timestamp_basis='receipt_derived_approximate'")
        self.assertIn('Identity unavailable',self.text('classification'));self.assertEqual(self.text('intermittent'),'—')
        self.assertIn('approximate',self.text('watermark'))
    def test_hourly_conservation_requires_exact(self):
        self.mutate('snap.screen.target_hourly_positive_frames[0]--')
        self.assertEqual(self.text('continuous'),'—');self.assertIn('interval totals',self.text('status'))
    def test_listen_explicit_and_hash_stop(self):
        self.mutate('snap.listening_authorized=true')
        self.assertEqual(self.page.evaluate('starts'),0);self.page.locator('#listen').click();self.assertEqual(self.page.evaluate('starts'),1)
        self.page.evaluate("location.hash='other'");self.page.wait_for_function('stops===1');self.assertEqual(self.text('listen'),'Listen live')
    def test_unavailable_not_zero(self):
        self.mutate('snap=null');self.assertEqual(self.text('continuous'),'—');self.assertEqual(self.text('mic'),'Unavailable')
    def test_mobile_and_desktop_no_horizontal_overflow(self):
        for width,height in [(390,844),(1440,950)]:
            self.page.set_viewport_size({'width':width,'height':height})
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
    def test_no_transport_latency_invention(self):
        self.page.locator('section').first.locator('summary').click()
        self.assertTrue(self.page.locator('#captureLatency').is_visible())
        self.assertEqual(self.text('captureLatency'),'Unavailable');self.assertEqual(self.text('displayLatency'),'Unavailable')
    def test_incomplete_coverage_zero_not_absence(self):
        self.mutate("snap.screen.target_positive_frames=0;snap.screen.target_longest_candidate_span_frames=0;snap.screen.target_30min_candidate=false;snap.screen.target_60min_candidate=false;snap.screen.target_hourly_positive_frames=Array(24).fill(0)")
        self.assertIn('no current absence conclusion',self.text('status'))
if __name__=='__main__':unittest.main()

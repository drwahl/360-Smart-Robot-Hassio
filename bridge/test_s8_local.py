import base64
import copy
import json
import tempfile
import unittest
from pathlib import Path
from s8_local import Store, map_metadata, render_map, unpack_grid
from s8_commands import settings, movement

# Tiny synthetic raw LZ4 block; no private room names or floor plan in git.
def sample_map():
    grid=bytes([127,127,127,127,0,255,255,0,0,255,255,0,127,0,0,127])
    blob=bytes([0xf0,1])+grid  # final 16-byte literal sequence
    return {'mapId':1,'width':4,'height':4,'resolution':0.05,
            'x_min':0.0,'y_min':0.0,'lz4_len':len(blob),
            'map':base64.b64encode(blob).decode(),
            'smartArea':{'value':[{'id':0,'name':base64.b64encode(b'Test room').decode(),
                                  'vertexs':[[50,50],[150,50],[150,150],[50,150]]}]},
            'area':[],'chargeHandlePos':[1,1]}

class LocalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.map=sample_map()

    def test_map(self):
        m=self.map
        self.assertEqual(len(unpack_grid(m)),m['width']*m['height'])
        self.assertEqual(len(map_metadata(m)['rooms']),1)
        self.assertTrue(render_map(m).startswith(b'\x89PNG\r\n\x1a\n'))

    def test_render_orientation_matches_app(self):
        # App orientation (confirmed by user on the S8): stored row order, x mirrored.
        import io
        from PIL import Image
        grid=bytearray([127]*16); grid[0]=0  # wall at stored cell (col 0, row 0)
        blob=bytes([0xf0,1])+bytes(grid)
        m=dict(self.map,map=base64.b64encode(blob).decode(),lz4_len=len(blob),smartArea={'value':[]},area=[])
        m.pop('chargeHandlePos',None)
        im=Image.open(io.BytesIO(render_map(m,scale=1))).convert('RGB')
        self.assertEqual(im.getpixel((3,0)),(45,45,45))   # top-right in the app view
        self.assertNotEqual(im.getpixel((0,0)),(45,45,45))
        self.assertNotEqual(im.getpixel((3,3)),(45,45,45))

    def test_map_frame_matches_render(self):
        """The card places overlays with map_frame(); it must agree with render_map's transform."""
        import io
        from PIL import Image
        from s8_local import map_frame
        m=dict(self.map,smartArea={'value':[]},
               area=[{'id':0,'active':'forbid','forbidType':'all','vertexs':[[0,0],[50,0],[50,50],[0,50]]}])
        m.pop('chargeHandlePos',None)
        f=map_frame(m); s=10
        def px(x,y): return ((f['width']-(x/1000-f['x_min'])/f['resolution'])*s,((y/1000-f['y_min'])/f['resolution'])*s)
        # zone covers cell (0,0) -> image top-right cell at scale 10
        cx,cy=px(25,25)
        self.assertTrue(f['width']*s-s <= cx <= f['width']*s and 0 <= cy <= s)
        bare=Image.open(io.BytesIO(render_map(m,scale=s,overlays=False))).convert('RGB')
        drawn=Image.open(io.BytesIO(render_map(m,scale=s))).convert('RGB')
        self.assertNotEqual(bare.getpixel((int(cx),int(cy))),drawn.getpixel((int(cx),int(cy))))  # overlay landed there
        self.assertEqual(bare.size,(f['width']*s,f['height']*s))

    def test_invalid_map(self):
        m=dict(self.map);m['map']=m['map'][:-8]
        with self.assertRaises(ValueError): unpack_grid(m)

    def test_revision_and_floor_storage(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db');m=copy.deepcopy(self.map)
            s.put_map(m);s.put_map(m)
            self.assertEqual(len(s.revisions(m['mapId'])),1)
            m2=copy.deepcopy(m);m2['mapId']=10;s.put_map(m2)
            self.assertEqual(len(s.maps()),2)
            m['area'].append({'active':'line','vertexs':[[0,0],[1,1]]})
            s.put_map(m)
            self.assertEqual(len(s.revisions(m['mapId'])),2)
            self.assertEqual(s.get_revision(s.revisions(m['mapId'])[0]['revision_id'])['area'][-1]['active'],'line')

    def test_dock_learned_from_charging_pos(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db')
            s.update_status({'mode':'sweep','pos':[5000,5000],'cleanId':'SN-1'})
            self.assertIsNone(s.dock('SN-1'))                       # not charging: not the dock
            s.update_status({'mode':'charge','pos':[-28,27],'phi':-3121,'cleanId':'SN-1'})
            self.assertEqual(s.dock('SN-1')['pos'],[-28,27])
            s.update_status({'mode':'idle','pos':[6930,3194],'cleanId':'SN-1'})
            self.assertEqual(s.dock('SN-1')['pos'],[-28,27])        # leaving the dock doesn't move it
            self.assertIsNone(s.dock('SN-2'))                       # per map

    def test_history_not_fabricated_from_charging(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db');s.update_status({'mode':'fullcharge','cleanTime':3534,'cleanId':'old'})
            s.update_status({'mode':'fullcharge','cleanTime':3535,'cleanId':'old'})
            self.assertEqual(s.history(),[])
            s.update_status({'mode':'totalClean','cleanTime':1,'cleanId':'new'})
            self.assertEqual(len(s.history()),1)
            s.update_status({'mode':'charge','cleanTime':60,'cleanArea':2,'cleanId':'new'})
            self.assertIsNotNone(s.history()[0]['ended_at'])

    def test_history_matches_real_s8_sequence(self):
        # Replay of today's real runs: sweep -> pause -> sweep -> pause -> backcharge -> idle,
        # with cleanTime/cleanArea stuck at stale values from an older run.
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db')
            stale={'cleanTime':3534,'cleanArea':66,'cleanId':'SN-1'}
            for mode in ('idle','sweep','pause','sweep','pause','backcharge','idle','dormant'):
                s.update_status(dict(stale,mode=mode))
            h=s.history()
            self.assertEqual(len(h),1)  # pause/resume/backcharge stay in one run
            self.assertEqual((h[0]['mode'],h[0]['end_mode']),('sweep','idle'))
            self.assertIsNone(h[0]['area']); self.assertIsNone(h[0]['duration'])  # stale counters not trusted
            # A run where the counters do advance records them.
            s.update_status({'mode':'sweep','cleanTime':0,'cleanArea':0,'cleanId':'SN-2'})
            s.update_status({'mode':'charge','cleanTime':900,'cleanArea':20,'cleanId':'SN-2'})
            self.assertEqual((s.history()[0]['duration'],s.history()[0]['area']),(900,20))

    def test_stories_keyed_by_clean_id(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db')
            a=copy.deepcopy(self.map); a['cleanId']='SN1-1600000200'
            b=copy.deepcopy(self.map); b['cleanId']='SN1-1600000100'  # same mapId, different story
            s.put_map(a); s.put_map(b)
            ids=[x['story_id'] for x in s.stories()]
            self.assertEqual(ids,['SN1-1600000100','SN1-1600000200'])  # oldest first
            s.update_status({'mode':'fullcharge','cleanId':'SN1-1600000200'})
            self.assertEqual([x['active'] for x in s.stories()],[False,True])
            s.rename_story('SN1-1600000100','Upstairs')
            self.assertEqual(s.stories()[0]['name'],'Upstairs')
            with self.assertRaises(ValueError): s.rename_story('SN1-1','x')
            with self.assertRaises(ValueError): s.rename_story('SN1-1600000100','')

    def test_clean_id_validation(self):
        from s8_local import valid_clean_id
        self.assertTrue(valid_clean_id('360TY000000000000-1600000200'))
        for bad in ('../etc-1','SN1-abc','SN1','SN 1-12',None,'a/b-1'):
            self.assertFalse(valid_clean_id(bad), bad)

    def test_alerts_from_error_state_and_lost(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db')
            ok={'mode':'sweep','errorState':[0],'cleanId':'SN-1','pos':[5,5]}
            self.assertEqual(s.track_status_alerts(ok,now=1),[])
            new=s.track_status_alerts(dict(ok,errorState=[7,3]),now=2)
            self.assertEqual(sorted(a['code'] for a in new),[3,7])
            self.assertEqual(s.track_status_alerts(dict(ok,errorState=[7,3]),now=3),[])  # no duplicates
            s.track_status_alerts(dict(ok,errorState=[7]),now=4)                       # 3 cleared
            self.assertEqual([a['code'] for a in s.active_alerts()],[7])
            s.track_status_alerts(ok,now=5)
            self.assertEqual(s.active_alerts(),[])
            # The real failure: reboot mid-clean -> cleanId '' and pos [0,0]
            lost=s.track_status_alerts({'mode':'idle','errorState':[0],'cleanId':'','pos':[0,0]},now=6)
            self.assertEqual([(a['category'],a['code']) for a in lost],[('lost',-1)])
            s.track_status_alerts(ok,now=7)
            self.assertEqual(s.active_alerts(),[])
            self.assertEqual(len(s.alert_history()),3)  # 7, 3, lost

    def test_notice_and_code_table(self):
        import s8_local
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'codes.json'
            p.write_text(json.dumps([{'source':'notice','code':6126,'category':'other','meaning':'Test meaning'}]))
            self.assertEqual(s8_local.load_code_table(p),1)
            s=Store(Path(d)/'state.db')
            a=s.track_notice({'level':1,'code':0,'title':'nouse','msg':{'code':6126,'message':'nouse'}},now=1)
            assert a is not None
            self.assertEqual((a['code'],a['message']),(6126,'Test meaning'))
            self.assertEqual(s.active_alerts(),[])  # notices are one-shot
            self.assertIsNotNone(s.track_notice({'msg':{'code':6126}},now=2))  # can fire again
            u=s.track_notice({'msg':{'code':4242}},now=3); assert u is not None
            self.assertIn('unknown code', u['message'])
            self.assertIsNone(s.track_notice({'msg':{'code':0}}))

    def test_local_consumable_reset(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db')
            s.update_material({'filterTotal':100,'filterConsume':22})
            self.assertEqual(s.materials()['filter']['remaining_percent'],78)
            s.reset_material('filter')
            self.assertEqual(s.materials()['filter']['remaining_percent'],100)
            s.update_material({'filterTotal':100,'filterConsume':32})
            self.assertEqual(s.materials()['filter']['remaining_percent'],90)

    def test_command_builders_only(self):
        self.assertEqual(settings('auto_boost',False).data,{'cmd':'setAutoBoost','value':0})
        self.assertEqual(movement('dock').data,{'cmd':'start'})
        for a in ('start','pause','resume','dock'): self.assertTrue(movement(a).verified_on_s8, a)
        for a in ('edge','spot'): self.assertFalse(movement(a).verified_on_s8, a)
        self.assertEqual(movement('rooms',room_ids=[3,1,3]).data,{'mode':'areaClean','areaId':[1,3]})
        with self.assertRaises(ValueError): movement('rooms',room_ids=[])
        with self.assertRaises(ValueError): movement('rooms',room_ids=['1'])
        self.assertEqual(settings('suction','max').infoType,'21022')
        with self.assertRaises(ValueError): settings('suction',0)
        with self.assertRaises(ValueError): settings('volume',11)
        with self.assertRaises(ValueError): settings('led',1)

    def test_find_and_reboot_builders(self):
        f = movement('find')
        self.assertEqual((f.infoType, f.data, f.verified_on_s8), ('21020', {'ctrlCode': 3010}, False))
        r = movement('reboot')
        self.assertEqual((r.infoType, r.data, r.verified_on_s8), ('21024', {'cmd': 'reboot', 'value': 0}, False))
        self.assertEqual(movement('reboot', delay_ms=60000).data['value'], 60000)
        for bad in (-1, 60001, 1.5, '100', True):
            with self.assertRaises(ValueError, msg=bad): movement('reboot', delay_ms=bad)

def load_tests(loader, tests, pattern):
    """Map-lifecycle tests live in test_s8_maps; include them in the standard test command."""
    import test_s8_maps
    tests.addTests(loader.loadTestsFromModule(test_s8_maps))
    return tests

if __name__=='__main__': unittest.main()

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

    def test_history_not_fabricated_from_charging(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'state.db');s.update_status({'mode':'fullcharge','cleanTime':3534,'cleanId':'old'})
            s.update_status({'mode':'fullcharge','cleanTime':3535,'cleanId':'old'})
            self.assertEqual(s.history(),[])
            s.update_status({'mode':'totalClean','cleanTime':1,'cleanId':'new'})
            self.assertEqual(len(s.history()),1)
            s.update_status({'mode':'charge','cleanTime':60,'cleanArea':2,'cleanId':'new'})
            self.assertIsNotNone(s.history()[0]['ended_at'])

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
        self.assertFalse(movement('dock').verified_on_s8)
        with self.assertRaises(ValueError): settings('suction',0)

if __name__=='__main__': unittest.main()

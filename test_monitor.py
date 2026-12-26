import unittest
import json
from unittest.mock import patch
from monitor import load_config
from monitor import classify,apply_results,variant_key,option_choices,LENGTH_PATTERN,alert_groups,save_state,load_state
from cryptography.fernet import Fernet
from pathlib import Path
from tempfile import TemporaryDirectory

class TestMonitor(unittest.TestCase):
    def test_button_states(self):
        chosen={'Size S':'true','Regular Cup':'true'}
        self.assertEqual(classify(chosen,True,False),'available')
        self.assertEqual(classify(chosen,False,True),'out')
        self.assertIsNone(classify(chosen,False,False))
        self.assertIsNone(classify({'Size S':'false'},True,False))
        self.assertIsNone(classify(chosen,True,True))
    def test_transitions(self):
        row={'key':'test','status':'available','checked_at':'now'}
        s,a=apply_results({},[row]);self.assertEqual(len(a),1)
        s,a=apply_results(s,[dict(row,status='unverified')]);self.assertFalse(a)
        s,a=apply_results(s,[row]);self.assertFalse(a)
        s,a=apply_results(s,[dict(row,status='out')]);self.assertFalse(a)
        s,a=apply_results(s,[row]);self.assertEqual(len(a),1)
    def test_normalised_lengths(self):
        item={'url':'example','size':'S'}
        self.assertEqual(variant_key(item,'Regular Cup A-C','+2" Longer'),variant_key(item,'Regular cup (A-C)','+5 CM Longer'))
        self.assertEqual(option_choices(['Regular Length','+2" Longer'],LENGTH_PATTERN,'any'),['Regular Length','+2" Longer'])
        self.assertEqual(option_choices([],LENGTH_PATTERN,'any'),[None])
    def test_regular_length_if_offered(self):
        self.assertEqual(option_choices(['Regular Length','+2" Longer'],LENGTH_PATTERN,'regular_if_offered'),['Regular Length'])
        self.assertEqual(option_choices([],LENGTH_PATTERN,'regular_if_offered'),[None])
        with self.assertRaises(ValueError):
            option_choices(['+2" Longer'],LENGTH_PATTERN,'regular_if_offered')
    def test_multiple_sizes_for_same_product(self):
        cfg={'state_key':Fernet.generate_key().decode('ascii'),'items':[['123','S','any','regular_if_offered']]}
        extra=[['123','XS','bigger','regular']]
        with patch.dict('os.environ',{'WATCH_CONFIG':json.dumps(cfg),'WATCH_EXTRA':json.dumps(extra)}):
            _,items=load_config()
            self.assertEqual([i['size'] for i in items],['S','XS'])
            self.assertEqual(items[1]['length'],'regular_if_offered')
            self.assertEqual(items[1]['cup'],'bigger')
            self.assertNotEqual(variant_key(items[0],'Bigger Cup','Regular Length'),variant_key(items[1],'Bigger Cup','Regular Length'))
        with patch.dict('os.environ',{'WATCH_CONFIG':json.dumps(cfg),'WATCH_EXTRA':json.dumps(cfg['items'])}):
            with self.assertRaises(ValueError):
                load_config()

    def test_exclusions_preserve_unrelated_variants(self):
        cfg={'state_key':Fernet.generate_key().decode('ascii'),'items':[['123','S','any','regular'],['456','XS','bigger','longer']]}
        extra={'remove':['123','789'],'add':[['123','XS','regular','regular'],['789','S','any','regular'],['987','S','any','regular']]}
        with patch.dict('os.environ',{'WATCH_CONFIG':json.dumps(cfg),'WATCH_EXTRA':json.dumps(extra)}):
            _,items=load_config()
            self.assertEqual([(i['url'].split('=')[-1],i['size'],i['cup'],i['length']) for i in items],
                             [('456','XS','bigger','longer'),('987','S','any','regular_if_offered')])
        with patch.dict('os.environ',{'WATCH_CONFIG':json.dumps(cfg),'WATCH_EXTRA':json.dumps({'remove':'123','add':[]})}):
            with self.assertRaises(ValueError):
                load_config()
    def test_encrypted_state(self):
        f=Fernet(Fernet.generate_key())
        with TemporaryDirectory() as d:
            p=Path(d)/'state.enc'
            data={'example product':{'status':'out'}}
            save_state(f,p,data)
            self.assertNotIn(b'example product',p.read_bytes())
            self.assertEqual(load_state(f,p),data)
if __name__=='__main__': unittest.main()

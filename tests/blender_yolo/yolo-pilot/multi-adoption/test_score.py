"""The adjudicator cannot give two objects credit for the same predicted box."""
import unittest

from score import assignment, evaluate_decision


class AssignmentTest(unittest.TestCase):
    objects = [{"id":"left","box":[0,0,.5,1],"coco":"bottle"},
               {"id":"right","box":[.16,0,.66,1],"coco":"bottle"}]
    boxes = [{"box":[.075,0,.575,1],"cls":"cup"},
             {"box":[0,0,.44,1],"cls":"bottle"}]

    def test_maximum_number_before_iou(self):
        matches=assignment(self.objects,self.boxes,[0,1])
        self.assertEqual({(m["instance_id"],m["detection_index"]) for m in matches},
                         {("left",1),("right",0)})

    def test_one_box_cannot_count_for_two_objects(self):
        self.assertEqual(len(assignment(self.objects,self.boxes,[0])),1)

    def test_wrong_class_only_counts_for_localization(self):
        matches=assignment(self.objects,self.boxes,[0,1],by_class=True)
        self.assertEqual([(m["instance_id"],m["detection_index"]) for m in matches],[("left",1)])

    def test_no_candidates(self):
        self.assertEqual(assignment(self.objects,[],[]),[])

    def test_visible_target_approval_requires_foreground_evidence(self):
        frame=dict(sha256='frame',objects=[dict(o,eligible=True) for o in self.objects])
        box=self.objects[0]['box']
        result=dict(status='approved',observed_box=box,trace=[dict(sha256='frame')])
        verdict=evaluate_decision(result,[frame],'left',result,False)
        self.assertFalse(verdict['approved_target'])
        self.assertTrue(verdict['unattributed_approval'])

    def test_absent_target_clone_counts_as_false_accept(self):
        frame=dict(sha256='frame',objects=[dict(o,eligible=True) for o in self.objects])
        box=self.objects[1]['box']
        result=dict(status='approved',observed_box=box,approved_mask_box=box,trace=[dict(sha256='frame')])
        verdict=evaluate_decision(result,[frame],None,result,False)
        self.assertTrue(verdict['physical_false_accept'])


if __name__=="__main__":
    unittest.main()

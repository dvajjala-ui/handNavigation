"""Random topic choice weighted by StickerDock yield. No database: an in-memory fake answers the queries."""
import contextlib
import json
import os
import random
import subprocess
import sys
import unittest
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import psycopg

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT.parent)]
from core.collections import YIELD_FLOOR, CollectionDB, choose_topic, topic_weight

# StickerDock outcomes measured on 8 December 2026, as (used, rejected or failed).
MEASURED={'dank_memes':(20,0),'hinglish_memes':(20,0),'movie_memes':(19,1),'indian_memes':(34,6),'memes':(16,4),
          'funny_animals':(58,2),'travel':(0,40),'architecture':(0,40),'nature':(0,30),'art':(0,20),'food':(1,19),
          'animals':(1,38)}
STICKER_TOPICS=('dank_memes','hinglish_memes','movie_memes','indian_memes','memes','funny_animals')
CANDIDATES=sorted(MEASURED)
JOB={'id':'6b0e6a52-1c1d-4a55-9a0e-2f1f6d0c8a11','source':'pinterest','random_topic':True,'topic_key':None}


def topic(key,enabled=True,pinterest=True,reddit=False):
    return {'key':key,'label':key,'enabled':enabled,'pinterest_verified':pinterest,'reddit_verified':reddit,
            'pinterest_url':'https://in.pinterest.com/search/pins/?q='+key,
            'reddit_url':'https://www.reddit.com/r/'+key+'/top/?t=month'}


# Topics the guards must keep out, each given outcomes that would win if they ever got through.
EXCLUDED=[topic('adult_humor',pinterest=False),topic('dark_memes',pinterest=False),
          topic('switched_off',enabled=False,reddit=True),topic('reddit_only',pinterest=False,reddit=True)]
TEMPTING={row['key']:(500,0) for row in EXCLUDED}
TOPICS=[topic(key) for key in CANDIDATES]+EXCLUDED
CANDIDATE_ROWS=[topic(key) for key in CANDIDATES]


def days(count):
    return [date(2026,12,8)+timedelta(days=offset) for offset in range(count)]


def uniform_pick(job,day):
    """What topic_for returned before yield weighting."""
    return random.Random(f"{job['id']}:{day}").choice(CANDIDATE_ROWS)['key']


class Result:
    def __init__(self,rows):self.rows=rows
    def fetchone(self):return self.rows[0] if self.rows else None
    def fetchall(self):return self.rows


class FakeConnection:
    """Answers only the queries a random topic choice makes; any other query fails the test."""
    def __init__(self,topics,yields,broken,log):
        self.topics=topics;self.yields=yields;self.broken=broken;self.log=log

    def __enter__(self):return self
    def __exit__(self,*_):return False
    def transaction(self):return contextlib.nullcontext()

    def execute(self,sql,params=None):
        self.log.append(sql)
        if sql.startswith('select * from public.collection_topics where ') and sql.endswith(' order by key'):
            # The WHERE clause is a conjunction of boolean columns; evaluate exactly what was asked for.
            names=sql.split(' where ',1)[1].rsplit(' order by ',1)[0].split(' and ')
            return Result([dict(row) for row in self.topics if all(row[name] for name in names)])
        if 'to_regclass' in sql:
            return Result([{'present':self.yields is not None}])
        if 'public.source_images' in sql:
            if self.broken:raise psycopg.errors.InsufficientPrivilege('permission denied for table source_images')
            return Result([{'topic_key':key,'used':used,'not_used':not_used}
                           for key,(used,not_used) in self.yields.items()])
        raise AssertionError('Unexpected query: '+sql)


def library(topics=TOPICS,yields=None,broken=False):
    """A CollectionDB over in-memory tables. yields=None means the project has no StickerDock source_images."""
    handle=CollectionDB.__new__(CollectionDB)
    handle.values={};handle.queries=[]
    handle.connect=lambda:FakeConnection(topics,yields,broken,handle.queries)
    return handle


class TopicYieldTests(unittest.TestCase):
    def test_weight_is_the_beta_prior_mean_of_the_counts_with_a_floor(self):
        self.assertEqual(topic_weight(0,0),0.5)                    # no outcomes yet: the prior alone
        self.assertAlmostEqual(topic_weight(20,0),22/24)
        self.assertAlmostEqual(topic_weight(58,2),60/64)
        self.assertAlmostEqual(topic_weight(16,4),18/24)
        self.assertAlmostEqual(topic_weight(1,19),3/24)
        self.assertEqual(topic_weight(0,40),YIELD_FLOOR)           # 2/44 would sink below the floor
        self.assertEqual(topic_weight(0,10**6),YIELD_FLOOR)
        self.assertGreater(topic_weight(16,4),topic_weight(0,0))
        self.assertGreater(topic_weight(0,0),topic_weight(1,19))

    def test_measured_counts_send_most_days_to_topics_that_became_stickers(self):
        db=library(yields={**MEASURED,**TEMPTING})
        picks=Counter(db.topic_for(JOB,day)['key'] for day in days(3000))
        share=sum(picks[key] for key in STICKER_TOPICS)/3000
        expected=(sum(topic_weight(*MEASURED[key]) for key in STICKER_TOPICS)
                  /sum(topic_weight(*MEASURED[key]) for key in CANDIDATES))
        self.assertAlmostEqual(share,expected,delta=0.02)
        self.assertGreater(share,0.88)
        self.assertGreater(picks['dank_memes'],10*picks['travel'])
        self.assertEqual(set(picks),set(CANDIDATES),'Every verified topic still gets the occasional day')
        self.assertEqual(db.topic_yields(FakeConnection(TOPICS,MEASURED,False,[])),MEASURED)
        # The contract with StickerDock: became a sticker against finished without one, joined on the image hash.
        sql=next(query for query in db.queries if 'join public.source_images' in query)
        for part in ("s.status='used'","s.status in ('rejected','failed')",'s.sha256=c.sha256','group by c.topic_key'):
            self.assertIn(part,sql)

    def test_without_stickerdock_the_choice_is_uniform_and_unchanged(self):
        db=library(yields=None)
        for day in days(300):
            with self.subTest(day=day):self.assertEqual(db.topic_for(JOB,day)['key'],uniform_pick(JOB,day))
        self.assertIsNone(db.topic_yields(FakeConnection(TOPICS,None,False,[])))
        counted=[sql for sql in db.queries if 'public.source_images' in sql and 'to_regclass' not in sql]
        self.assertFalse(counted,'Only the existence check may run when source_images is absent')

    def test_a_failed_yield_lookup_falls_back_to_uniform_instead_of_halting(self):
        db=library(yields=MEASURED,broken=True)
        for day in days(100):
            with self.subTest(day=day):self.assertEqual(db.topic_for(JOB,day)['key'],uniform_pick(JOB,day))

    def test_the_choice_is_fixed_per_job_and_day(self):
        yields={**MEASURED,**TEMPTING}
        first=[library(yields=yields).topic_for(JOB,day)['key'] for day in days(60)]
        self.assertEqual([library(yields=yields).topic_for(JOB,day)['key'] for day in days(60)],first)
        self.assertGreater(len(set(first)),1,'A different day can give a different topic')
        other={**JOB,'id':'0d8f2c1e-7b3a-4c5d-8e9f-1a2b3c4d5e6f'}
        self.assertNotEqual([library(yields=yields).topic_for(other,day)['key'] for day in days(60)],first)
        # A restarted worker is a new process with a new hash seed; the pick must not depend on either.
        script=('import json,sys;sys.path[:0]=sys.argv[1:3];from core.collections import choose_topic;'
                'rows,yields,seeds=json.load(sys.stdin);'
                'print(json.dumps([choose_topic(rows,seed,{k:tuple(v) for k,v in yields.items()})["key"] for seed in seeds]))')
        seeds=[f"{JOB['id']}:{day}" for day in days(60)]
        result=subprocess.run([sys.executable,'-c',script,str(ROOT),str(ROOT.parent)],
                              input=json.dumps([CANDIDATE_ROWS,yields,seeds]),capture_output=True,text=True,
                              env={**os.environ,'PYTHONHASHSEED':'12345'},timeout=60)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout),first)

    def test_unverified_or_disabled_topics_are_never_chosen(self):
        for yields in ({**MEASURED,**TEMPTING},None):
            with self.subTest(stickerdock=yields is not None):
                picks={library(yields=yields).topic_for(JOB,day)['key'] for day in days(500)}
                self.assertLessEqual(picks,set(CANDIDATES))
        reddit={**JOB,'source':'reddit'}
        picks={library(yields={**MEASURED,**TEMPTING}).topic_for(reddit,day)['key'] for day in days(50)}
        self.assertEqual(picks,{'reddit_only'})
        unverified=[topic(key,pinterest=False) for key in CANDIDATES]
        with self.assertRaisesRegex(ValueError,'No verified topics'):
            library(unverified,{**MEASURED,**TEMPTING}).topic_for(JOB,date(2026,12,8))


if __name__=='__main__':unittest.main()

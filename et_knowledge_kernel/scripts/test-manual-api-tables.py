"""Conservative boundary checks for multi-page bordered API tables."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'adapters/project'))
from manual_tables import api_table_bundles, cell_lines


class Page:
    def __init__(self, rows, boxes):
        self.rect = SimpleNamespace(height=842)
        self.table = SimpleNamespace(rows=rows, bbox=boxes['table'])
        self.boxes = boxes

    def find_tables(self):
        return SimpleNamespace(tables=[self.table])

    def get_textbox(self, rect):
        return self.boxes[tuple(rect)]


def row(y, end, cells=2):
    return SimpleNamespace(bbox=(90, y, 500, end), cells=[(90,y,500,end)]*cells)


class Tables(unittest.TestCase):
    def setUp(self):
        a = [row(700,715), row(715,730), row(730,760)]
        b = [row(70,95), row(95,120), row(120,145), row(145,165,1)]
        self.pdf = [Page(a, {'table':(90,700,500,760), a[0].bbox:'Function UNIT_Enable',
                             a[1].bbox:'int UNIT_Enable(void)', a[-1].bbox:'Parameter enables the clock.'}),
                    Page(b, {'table':(90,70,500,165), b[-1].bbox:'UNIT_Enable example'})]
        self.pages = {1:['Guide', '', 'Function UNIT_Enable', 'int UNIT_Enable(void)',
                         'Parameter enables the clock.', '', 'Footer'],
                      2:['Guide', '', 'Return: OK.', 'Restrictions apply.', '', 'UNIT_Enable example']}

    def bundles(self, scopes=[[1,2]]):
        def proof(page, table, lines, first, last, y):
            return (page is self.pdf[0] and (first,last)==(3,5) or
                    page is self.pdf[1] and (first,last)==(3,4))
        with patch('manual_tables.cell_lines', side_effect=proof):
            return list(api_table_bundles(self.pdf, self.pages, scopes))

    def test_continuation_is_a_complete_scoped_table(self):
        [(parts, fragments)] = self.bundles()
        self.assertEqual(parts, [[1,3,5],[2,3,4]])
        self.assertIn('Restrictions apply.', fragments[1])
        self.assertNotIn('Footer', fragments[0])
        self.assertFalse(self.bundles([[1,1]]))

    def test_ambiguous_identity_or_geometry_is_rejected(self):
        self.pdf[1].boxes[self.pdf[1].table.rows[-1].bbox] = 'OTHER example'
        self.assertFalse(self.bundles())
        self.pdf[1].boxes[self.pdf[1].table.rows[-1].bbox] = 'UNIT_EnableExtra example'
        self.pages[2][-1] = 'UNIT_EnableExtra example'
        self.assertFalse(self.bundles())
        self.pages[2][-1] = 'UNIT_Enable example'
        self.pdf[1].boxes[self.pdf[1].table.rows[-1].bbox] = 'UNIT_Enable example'
        self.pdf[1].table.bbox = (95,70,500,165)
        self.assertFalse(self.bundles())

    def test_cell_proof_includes_short_tail_and_excludes_neighbour(self):
        cell = (10,10,100,30)
        table = SimpleNamespace(rows=[SimpleNamespace(bbox=cell, cells=[cell])])
        def line(text, x, y):
            return {'spans':[{'chars':[{'c':c, 'bbox':(x+i,y,x+i+1,y+1)}
                                      for i,c in enumerate(text)]}]}
        page = SimpleNamespace(get_text=lambda _: {'blocks':[{'lines':[line('Main',20,12),
            line('No',20,20), line('Outside',110,20)]}]})
        self.assertTrue(cell_lines(page,table,['Main','No'],1,2,30))
        self.assertFalse(cell_lines(page,table,['Main'],1,1,30))
        self.assertFalse(cell_lines(page,table,['Main','No','Outside'],1,3,30))
        self.assertFalse(cell_lines(page,table,['Main','Outside','No'],1,3,30))


if __name__ == '__main__':
    unittest.main()

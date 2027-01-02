import pytest
from openskydive_bridge.which_one import rows_that_fit

FILES = ["Invoice March.pdf, 2 MB", "Invoice April.pdf, 1 MB", "Letter.docx, 1 MB"]
MAIL = ["Jo Brandt, Lunch, 3 mails", "Jo Winter, Holiday, 1 mail", "Mara Lind, Lunch, 1 mail"]


@pytest.mark.parametrize("request_, rows, chosen, fit", [
    ("Delete Jo's mail", MAIL, 0, 2),
    ("Open the invoice", FILES, 1, 2),
    ("Open the April invoice", FILES, 1, 0),  # the request says which
    ("Answer Jo about the holiday", MAIL, 1, 0),  # by another part of the row
    ("Answer Mara", MAIL, 2, 0),
    ("Delete the mails of Jo", MAIL, 0, 2),  # a word that every such row has says nothing
    ("Delete both mails from Jo", MAIL, 0, 0),
    ("Delete every invoice", FILES, 0, 0),
    ("Delete the first mail", MAIL, 0, 0),  # the row was not chosen by its name
    ("Open the invoice", ["Invoice March.pdf", "Invoice March.pdf"], 0, 0),  # one thing in two lists
    ("Open report.docx", ["report.docx, 1 KB", "report final.docx, 2 KB"], 0, 0),  # all of its name, and not all of the other's
    ("Open report.docx", ["report.docx, 1 KB", "report final.docx, 2 KB"], 1, 2),
    ("Open the documents folder", ["Documents", "Documents Backup"], 0, 0),
    ("Open the first invoice", FILES, 0, 0),
    ("Open the latest invoice", FILES, 0, 0),
    ("Open the bigger invoice", FILES, 0, 0),
    ("Delete Invoice March.pdf\nNow open the other invoice", FILES, 1, 0),
    ("Delete the three invoices", FILES, 0, 0),
    ("Give Jo three days", MAIL, 0, 2),  # a number of something else
    ("Borra todos los mails de Jo", MAIL, 0, 0),
    ("Supprime toutes les mails de Jo", MAIL, 0, 0),
    ("把 Jo 的所有邮件删除", MAIL, 0, 0),
    ("Удали все письма Jo", MAIL, 0, 0),
])
def test_rows_that_the_request_fits_equally_well(request_, rows, chosen, fit):
    assert len(rows_that_fit(request_, rows, rows[chosen])) == fit

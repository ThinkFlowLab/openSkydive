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
])
def test_rows_that_the_request_fits_equally_well(request_, rows, chosen, fit):
    assert len(rows_that_fit(request_, rows, rows[chosen])) == fit

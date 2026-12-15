from django.db import models
from django.utils.translation import gettext_noop

class ReviewRun(models.Model):
    owner = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    pages = models.JSONField()
    analysis = models.JSONField(default=dict)
    personas = models.JSONField(default=list)  # One invented persona per role, in role order; older runs hold a Persona snapshot or None.
    selected_role = models.IntegerField(null=True)
    steps = models.JSONField(default=list)
    baseline = models.TextField(blank=True)
    baseline_items = models.JSONField(default=list)  # The stored answer moved into the PolicyLens fields, for display only.
    evaluation = models.JSONField(default=dict)
    as_of = models.DateField(null=True)
    calls = models.JSONField(default=list)
    prompts = models.JSONField()
    model = models.CharField(max_length=100)
    provider = models.CharField(max_length=500)
    error = models.TextField(blank=True)
    language = models.CharField(max_length=2, default='ko')
    demo = models.CharField(max_length=20, blank=True)  # The demo document whose saved full run this run plays back instead of calling the model.
    created_at = models.DateTimeField(auto_now_add=True)


class SavedPolicy(models.Model):
    """One of the home page's five newest youth policies, run in full for every role once a day (server/background.py); a visitor's run plays it back."""
    id = models.CharField(primary_key=True, max_length=20)  # The briefing NewsItemId; a run playing it back holds it in ReviewRun.demo.
    rank = models.IntegerField()  # 0 is the newest.
    title = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    category = models.CharField(max_length=100)
    hue = models.IntegerField()
    approved = models.DateField()
    text = models.TextField()
    data = models.JSONField()  # The saved runs, in the format manage.py build_demo writes.
    data_en = models.JSONField(null=True)  # The same translated, as manage.py translate_demo does; None when that failed.
    built_at = models.DateTimeField(auto_now_add=True)


class IssueNote(models.Model):
    # A clause the moderator saw clash during the debate. Debated only if the user adds it, after the issues picked up front.
    run = models.ForeignKey(ReviewRun, on_delete=models.CASCADE, related_name='notes')
    step = models.IntegerField()  # Number (from 1, as shown) of the step whose moderator call wrote it.
    during = models.CharField(max_length=20)  # The issue being debated then.
    issue = models.TextField()
    reason = models.TextField()
    page = models.IntegerField()
    quote = models.TextField()
    search_terms = models.JSONField(default=list)  # Words the server searches with if the user adds this note to the debate.
    added_at = models.DateTimeField(null=True, blank=True)  # When the user added it to the debate; added notes are debated in this order.
    created_at = models.DateTimeField(auto_now_add=True)


class Source(models.Model):
    """A reviewed public document kept on the server for agents to look up."""
    doc_id = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=20, choices=[('policy', gettext_noop('정책')), ('opinion', gettext_noop('의견'))])
    title = models.CharField(max_length=300)
    issuer = models.CharField(max_length=200)
    version = models.CharField(max_length=200)
    source_url = models.URLField(max_length=1000)
    published_on = models.DateField(null=True)
    pages = models.JSONField()
    search_text = models.TextField(default='')  # compact() of title, issuer and pages, so a search runs in the database.
    digest = models.CharField(max_length=64, default='')  # Hash of what was loaded, so a restart skips unchanged rows.


class Chunk(models.Model):
    """About 180 characters of a source, the unit agents' evidence is searched by.

    On PostgreSQL the table also has an `embedding halfvec(768)` column (migration 0019), read and written with SQL.
    """
    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name='chunks')
    page = models.IntegerField()  # From 1, as shown.
    order = models.IntegerField()
    text = models.TextField()
    text_hash = models.CharField(max_length=16)  # Finds the vector embed_sources made for the same text.

    class Meta:
        unique_together = ('source', 'order')


class Persona(models.Model):
    """A synthetic person from NVIDIA Nemotron-Personas-Korea (CC BY 4.0). Only older runs took personas from here."""
    uuid = models.CharField(max_length=32, unique=True)
    persona = models.TextField()
    professional_persona = models.TextField()
    family_persona = models.TextField()
    sex = models.CharField(max_length=10)
    age = models.PositiveSmallIntegerField()
    marital_status = models.CharField(max_length=50)
    family_type = models.CharField(max_length=100)
    housing_type = models.CharField(max_length=100)
    education_level = models.CharField(max_length=50)
    occupation = models.CharField(max_length=200)
    district = models.CharField(max_length=100)
    province = models.CharField(max_length=50)



class SurveyResponse(models.Model):
    """One user-study participant's answers (server/survey.py), saved after every page so a dropout still shows how far they got."""
    participant = models.CharField(max_length=20, unique=True)
    order = models.JSONField()  # The two demo document keys in the order this participant saw them.
    stage = models.CharField(max_length=20)  # common, pre, experience, post, or done.
    phone = models.CharField(max_length=20, blank=True)  # Optional, only for the prize; exported apart from the answers.
    data = models.JSONField()  # The whole survey state: common answers, and per policy its pre and post answers, run id and which of A·B was PolicyLens.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

from django.db import models


class Conversation(models.Model):
    # named by the page, so a repeat of its first message finds it; readable only by the subject that opened it
    id = models.UUIDField(primary_key=True)
    subject = models.CharField(max_length=80)
    mode = models.CharField(max_length=16)
    created_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(db_index=True)

    def __str__(self) -> str:
        return str(self.id)


class Exchange(models.Model):
    """one question and its answer, with personal data masked; the id comes from the page and makes a repeat harmless"""

    id = models.UUIDField(primary_key=True)
    # the constraint is written by the migration with ON DELETE CASCADE: the role that deletes old conversations
    # may not read the messages in them
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="exchanges", db_constraint=False
    )
    question = models.TextField()
    # empty until the answer is ready
    status = models.CharField(max_length=24, blank=True)
    answer = models.TextField(blank=True)
    reply = models.JSONField(default=dict)
    chunk_ids = models.JSONField(default=list)
    model = models.CharField(max_length=80, blank=True)
    prompt_version = models.CharField(max_length=16, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["conversation", "created_at"])]

    def __str__(self) -> str:
        return str(self.id)

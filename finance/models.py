from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Account(models.Model):
    """Module 13: one account in the chart of accounts (cash, bank, income, expense, ...)."""

    class Type(models.TextChoices):
        ASSET = "asset", "Asset"
        LIABILITY = "liability", "Liability"
        EQUITY = "equity", "Equity"
        INCOME = "income", "Income"
        EXPENSE = "expense", "Expense"

    class Kind(models.TextChoices):
        CASH = "cash", "Cash"
        BANK = "bank", "Bank"

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=100)
    type = models.CharField(max_length=10, choices=Type.choices)
    kind = models.CharField(max_length=4, choices=Kind.choices, blank=True,
                            help_text="Only for asset accounts that hold money")
    is_active = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.label

    @property
    def label(self) -> str:
        return f"{self.code} - {self.name}"

    @property
    def is_money(self) -> bool:
        return bool(self.kind)

    @property
    def normal_side(self) -> str:
        return "debit" if self.type in (self.Type.ASSET, self.Type.EXPENSE) else "credit"


class JournalEntry(models.Model):
    """One balanced transaction. Its lines always have equal debits and credits."""

    class Voucher(models.TextChoices):
        RECEIPT = "receipt", "Receipt"
        PAYMENT = "payment", "Payment"
        TRANSFER = "transfer", "Transfer"
        JOURNAL = "journal", "Journal"
        AUTO = "auto", "Automatic"

    date = models.DateField(default=timezone.localdate, db_index=True)
    voucher = models.CharField(max_length=10, choices=Voucher.choices, default=Voucher.JOURNAL)
    memo = models.CharField("Description", max_length=200)
    party = models.CharField("Received from / paid to", max_length=150, blank=True)
    reference = models.CharField("Cheque / invoice no.", max_length=80, blank=True)
    source_key = models.CharField(max_length=80, blank=True, help_text="Set by automatic postings, e.g. payment:12")
    reversal_of = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["source_key"], condition=~Q(source_key=""), name="unique_journal_source_key"),
        ]

    def __str__(self):
        return f"{self.number} {self.memo}"

    @property
    def number(self) -> str:
        return f"JV-{self.pk:05d}" if self.pk else "JV-NEW"

    @property
    def total(self) -> int:
        return sum(line.debit for line in self.lines.all())

    @property
    def is_reversed(self) -> bool:
        return bool(self.pk) and JournalEntry.objects.filter(reversal_of=self).exists()


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    debit = models.BigIntegerField(default=0)
    credit = models.BigIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(debit__gt=0, credit=0) | Q(credit__gt=0, debit=0),
                name="journal_line_one_side_positive",
            ),
        ]

    def __str__(self):
        return f"{self.account.code} Dr {self.debit} Cr {self.credit}"
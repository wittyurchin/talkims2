"""HR tables: leave balances per employee, and leave requests."""

import uuid
from datetime import date, datetime

from sqlalchemy import Float, ForeignKey, Identity, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from talkims.models.identity import Employee
from talkims.platform.database import Base, utcnow


class LeaveBalance(Base):
    __tablename__ = "leave_balances"
    employee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True
    )
    leave_type: Mapped[str] = mapped_column(String(32), primary_key=True)  # hr.LEAVE_TYPES
    total: Mapped[float] = mapped_column(Float)  # days for the year
    used: Mapped[float] = mapped_column(Float)


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    number: Mapped[int] = mapped_column(Identity(start=2001), unique=True)  # LR-2001
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"))
    # Who the caller was recognised as or said they were (not verified).
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"))
    leave_type: Mapped[str] = mapped_column(String(32))
    start_date: Mapped[date]
    end_date: Mapped[date]
    days: Mapped[int]  # working days, Monday to Friday
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(32), default="Submitted")
    room: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    employee: Mapped[Employee] = relationship(lazy="joined")

from sqlalchemy import Boolean, Column, Integer, String, Text, ForeignKey, JSON, Table
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()

# Association table using custom PK column names
question_tags = Table(
    'questiontags',
    Base.metadata,
    Column('questionid', Integer, ForeignKey('questions.questionid'), primary_key=True),
    Column('tagid', Integer, ForeignKey('tags.tagid'), primary_key=True)
)
class Exam(Base):
    __tablename__ = "exams"

    examid = Column(Integer, primary_key=True, index=True)
    examboard = Column(String(50))
    subject = Column(String(100))
    qualificationlevel = Column(String(20))   # NEW
    tier = Column(String(20))
    papernumber = Column(String(10))
    speccode = Column(String(50))             # NEW
    boardcode = Column(String(50))            # NEW
    exammonth = Column(String(20))
    examyear = Column(Integer)

    questions = relationship("Question", back_populates="exam")


class Question(Base):
    __tablename__ = "questions"
    questionid = Column(Integer, primary_key=True, index=True)
    examid = Column(Integer, ForeignKey("exams.examid"))
    questionnumber = Column(Integer)
    subquestionnumber = Column(Integer)
    questiontext = Column(Text)
    questiontextraw = Column(Text)
    questiontextlatex = Column(Text)
    pagenumbers = Column(String)
    marks = Column(Integer)
    totalmarks = Column(Integer)
    category = Column(String(100))
    subcategory = Column(String(100))
    difficultylevel = Column(String(50))
    ismcq = Column(Boolean, default=False)
    is_placeholder = Column(Boolean, nullable=False, default=False)

    exam = relationship("Exam", back_populates="questions")
    answers = relationship("Answer", back_populates="question", cascade="all, delete-orphan")
    markingscheme = relationship("MarkingScheme", uselist=False, back_populates="question", cascade="all, delete-orphan")
    tables = relationship("QuestionTable", back_populates="question", cascade="all, delete-orphan")
    images = relationship("QuestionImage", back_populates="question", cascade="all, delete-orphan")
    tags = relationship("Tag", secondary=question_tags, back_populates="questions")

class Answer(Base):
    __tablename__ = "answers"
    answerid = Column(Integer, primary_key=True, index=True)
    questionid = Column(Integer, ForeignKey("questions.questionid"))
    answertext = Column(Text, nullable=False)
    extrainformation = Column(Text)
    mark = Column(Integer, nullable=False)
    ao = Column(String(10), nullable=False)
    specref = Column(String(50), nullable=False)

    question = relationship("Question", back_populates="answers")

class MarkingScheme(Base):
    __tablename__ = "markingschemes"
    markingschemeid = Column(Integer, primary_key=True, index=True)
    questionid = Column(Integer, ForeignKey("questions.questionid"))
    indicativecontent = Column(Text)

    question = relationship("Question", back_populates="markingscheme")
    levels = relationship("MarkingSchemeLevel", back_populates="markingscheme")

class MarkingSchemeLevel(Base):
    __tablename__ = "markingschemelevels"
    levelid = Column(Integer, primary_key=True, index=True)
    markingschemeid = Column(Integer, ForeignKey("markingschemes.markingschemeid"))
    level = Column(Integer)
    descriptor = Column(Text)
    marksrange = Column(String(50))

    markingscheme = relationship("MarkingScheme", back_populates="levels")

class QuestionTable(Base):
    __tablename__ = "questiontables"
    tableid = Column(Integer, primary_key=True, index=True)
    questionid = Column(Integer, ForeignKey("questions.questionid"))
    page = Column(Integer)
    tableindex = Column(Integer)

    question = relationship("Question", back_populates="tables")
    rows = relationship("TableRow", back_populates="table")

class TableRow(Base):
    __tablename__ = "tablerows"
    rowid = Column(Integer, primary_key=True, index=True)
    tableid = Column(Integer, ForeignKey("questiontables.tableid"))
    rowdata = Column(JSON)

    table = relationship("QuestionTable", back_populates="rows")

class QuestionImage(Base):
    __tablename__ = "questionimages"
    imageid = Column(Integer, primary_key=True, index=True)
    questionid = Column(Integer, ForeignKey("questions.questionid"))
    page = Column(Integer)
    imagepath = Column(Text)

    question = relationship("Question", back_populates="images")

class Tag(Base):
    __tablename__ = "tags"
    tagid = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)

    questions = relationship("Question", secondary=question_tags, back_populates="tags")


class HITLReview(Base):
    __tablename__ = "hitlreviews"

    reviewid = Column(Integer, primary_key=True, index=True)
    examid = Column(Integer, ForeignKey("exams.examid"), nullable=True)
    questionid = Column(Integer, ForeignKey("questions.questionid"), nullable=True)
    sourcepdf = Column(Text, nullable=True)
    pagefrom = Column(Integer, nullable=True)
    pageto = Column(Integer, nullable=True)
    reviewtype = Column(String(50), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    reason = Column(Text, nullable=False)
    proposeddata = Column(JSON, nullable=True)
    resolveddata = Column(JSON, nullable=True)

# 🐢 رسم بالسلحفاة — يعمل داخل المتصفح مباشرة
import turtle
import random

screen = turtle.Screen()
screen.bgcolor("#0b1120")
screen.title("Pyra Turtle")

colors = ["#2dd4a7", "#38bdf8", "#fbbf24", "#fb7185", "#a78bfa", "#67e8f9"]
t = turtle.Turtle()
t.speed(0)
t.width(2)

def star(size, col):
    t.pencolor(col)
    t.begin_fill()
    t.fillcolor(col)
    for _ in range(5):
        t.forward(size)
        t.right(144)
    t.end_fill()

for i in range(12):
    t.penup()
    t.goto(0, 0)
    t.setheading(i * 30)
    t.forward(90)
    t.pendown()
    star(55, random.choice(colors))

t.penup()
t.goto(0, -190)
t.color("#ffffff")
t.write("مرحبًا من Pyra ⚡", align="center", font=("Arial", 16, "bold"))

turtle.done()

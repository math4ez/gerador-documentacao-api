import express from "express";
import { z } from "zod";

export interface OrderInput {
  customer: string;
  quantity?: number;
}

export const orderSchema = z.object({
  customer: z.string(),
  quantity: z.number().optional()
});

const app = express();
const router = express.Router();

router.get("/orders/:id", (req, res) => {
  res.json({ id: req.params.id, status: "created" });
});

router.post("/orders", (req, res) => {
  if (!req.body?.customer) {
    return res.status(422).json({ error: "Cliente obrigatório" });
  }
  return res.status(201).json({ status: "created" });
});

app.use("/api", router);
app.listen(process.env.PORT || 3000);

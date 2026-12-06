const form = document.querySelector<HTMLFormElement>("#order-form");

form?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = localStorage.getItem("access_token");
  await fetch("/api/orders", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token ?? ""}`
    },
    body: JSON.stringify({ customer: "Matheus" })
  });
});
